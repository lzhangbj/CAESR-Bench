"""D4.1 representative artifact wiring; runtime admission remains fail-closed.

The CLI prepares a versioned package only. Actual dispatch requires an externally
qualified, complete runtime binding and explicit control quotas. No model route,
Pod authorization, or qualification is inferred from successful preparation.
"""
from __future__ import annotations
from caesrbench.runtime.allocation_timing import allocation_timing_kwargs

import argparse
from contextlib import contextmanager
import asyncio
import hashlib
import inspect
import json
import math
from pathlib import Path
import shutil
import signal
import threading
import time

from .d41_package import PreparedD41, prepare_d41
from .lifecycle import AcceptedArtifact
from .pipeline import (ControlLimits, ReleasedDevelopment, StageExecution,
                       StageHandoff, run_stage)
from .registry import load_profiles
from .schema import ContractError, FileIdentity, TaskBinding, TaskProfile, canonical_bytes, relative_path

GIB = 1024**3


def validate_d41_binding(prepared: PreparedD41, binding: TaskBinding):
    """Exact export boundary, independent of whether dispatch is admitted."""
    contract = prepared.contract
    public = {'public/'+name: sha for name, sha in contract['execution']['public_files'].items()}
    if {f.path: f.sha256 for f in binding.public_files} != public:
        raise ContractError('D4.1 public path/hash binding differs from prepared package')
    runtime = {f.path: f.sha256 for f in binding.runtime_files or ()}
    private = {f.path: f.sha256 for f in binding.private_files}
    if (private.get('metadata/execution_contract.json') != hashlib.sha256(prepared.contract_path.read_bytes()).hexdigest()
            or runtime.get('runtime/runtime_manifest.json') != contract['source']['runtime_manifest_sha256']):
        raise ContractError('D4.1 execution contract/runtime roles or identities differ')
    expected = {s: set() for s in binding.stage_inputs or {}}
    expected['development'] = set(public) | {'stage_code/'+n for n in contract['stage_inputs']['simulation']}
    for role, stage in [('simulation','execution'),('scoring','judge')]:
        expected[stage] = set(public) | {'runtime/runtime_manifest.json'}
        for name, sha in contract['stage_inputs'][role].items():
            if runtime.get('stage_code/'+name) != sha:
                raise ContractError('D4.1 stage code path/hash binding differs')
            expected[stage].add('stage_code/'+name)
        names = (['cases/'+case+'/'+name for case in contract['cases'] for name in contract['config']['input_files']]
                 if stage == 'execution' else [n for n in contract['private_files']
                     if any(n.startswith('cases/'+case+'/') for case in contract['cases'])])
        for name in names:
            if private.get('private/'+name) != contract['private_files'][name]:
                raise ContractError('D4.1 private input path/hash binding differs')
            expected[stage].add('private/'+name)
    if {stage:set(paths) for stage,paths in (binding.stage_inputs or {}).items()} != expected:
        raise ContractError('D4.1 stage allowlist differs from exact approved inputs')


class D41Backend:
    """Translate one bound stage to the existing isolated C2 backend.

    Only the simulation sees the submission; only scoring receives references.
    Constructing this adapter creates no Pod. prepare() is a real backend action.
    """
    def __init__(self, prepared: PreparedD41, accepted: AcceptedArtifact, *,
                 stage_id: str, case_id: str, directory: Path, controls: ControlLimits,
                 upstream: StageHandoff | None = None, sandbox_factory=None, launch_check=None):
        if stage_id not in ('execution', 'judge') or case_id not in prepared.contract['cases']:
            raise ContractError('Unexpected D4.1 stage/case')
        self.prepared, self.accepted = prepared, accepted
        self.stage_id, self.case_id, self.directory = stage_id, case_id, Path(directory)
        self.role = 'simulation' if stage_id == 'execution' else 'scoring'
        self.controls, self.upstream, self.sandbox_factory = controls, upstream, sandbox_factory
        if launch_check is not None and not callable(launch_check):
            raise ContractError('Launch check must be callable')
        self.launch_check = launch_check
        self.sandbox = None
        self.outcome = None

    @property
    def setup_deadline(self):
        return self.sandbox.setup_deadline if self.sandbox is not None else None

    def _create_sandbox(self):
        if self.sandbox is not None:
            raise ContractError('D4.1 allocation cannot be repeated')
        self.prepared.verify()
        contract = self.prepared.contract
        self.directory.mkdir(parents=True, exist_ok=False)
        if self.sandbox_factory is None:
            from caesrbench.tasks.c2_visual.cluster import C2ClusterSandbox
            factory = C2ClusterSandbox
        else:
            factory = self.sandbox_factory
        # The selected D4.1 source already uses the full workspace monitor. Do
        # not accidentally restore the legacy 200000-entry scratch restriction.
        resources = {**contract['execution']['stage_resources'][self.role], 'flexible_resources': True}
        self.sandbox = factory(self.directory/'backend', role=self.role, resources=resources,
            phase_seconds=resources['seconds'], queue_seconds=self.controls.queue_seconds)
        cache = self.directory/'cache'
        cache.mkdir()
        self.sandbox.dependency_cache_root = cache
        self.sandbox.controller_cache_root = cache

    async def _check_launch(self):
        if self.launch_check is not None:
            result = self.launch_check()
            if inspect.isawaitable(result):
                result = await result
            if result is False:
                raise ContractError('Launch check denied')

    async def allocate(self):
        if self.sandbox_factory is None and self.launch_check is None:
            raise ContractError('Native diagnostic allocation requires launch check')
        await self._check_launch()
        self._create_sandbox()
        return await self.sandbox.prepare_allocation(setup_seconds=self.controls.setup_seconds,
            cleanup_seconds=self.controls.cleanup_seconds, transfer_seconds=self.controls.transfer_seconds, training_pool=True, **allocation_timing_kwargs(self.controls))

    async def setup(self):
        if self.sandbox is None or self.setup_deadline is None:
            raise ContractError('D4.1 setup requires completed allocation')
        return await self.sandbox.supervise_setup(lambda: self._provision(split=True))

    async def prepare(self):
        """Legacy combined entry; split-aware orchestration calls allocate/setup."""
        await self._check_launch()
        self._create_sandbox()
        return await self._provision(split=False)

    async def _provision(self, *, split):
        self.prepared.verify()
        contract = self.prepared.contract
        options = {'setup_seconds': self.controls.setup_seconds} if split else {}
        allocation = await self.sandbox.prepare_cluster(self.prepared.runtime, self.prepared.public, **options)
        code = self.directory/'code'; code.mkdir()
        for name, sha in contract['stage_inputs'][self.role].items():
            FileIdentity(name, sha).verify(self.prepared.task_root/'stage_code')
            (code/name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(self.prepared.task_root/'stage_code'/name, code/name)
            FileIdentity(name, sha).verify(code)
        await self.sandbox.put_directory(code, '/runtime/stage/code', max_bytes=GIB)
        if self.stage_id == 'execution':
            self.accepted.verify()
            await self.sandbox.put_directory(self.accepted.directory/'artifact', '/runtime/stage/submission',
                max_bytes=contract['limits']['submission_bytes'], submission=True)
            episode = self.directory/'episode'; episode.mkdir()
            for name in contract['config']['input_files']:
                relative = 'cases/' + self.case_id + '/' + name
                FileIdentity(relative, contract['private_files'][relative]).verify(self.prepared.task_root/'package/private')
                (episode/name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(self.prepared.task_root/'package/private'/relative, episode/name)
                FileIdentity(name, contract['private_files'][relative]).verify(episode)
            await self.sandbox.put_directory(episode, '/runtime/stage/episode', max_bytes=GIB)
        else:
            if self.upstream is None:
                raise ContractError('Scoring requires execution handoff')
            handoff = self.upstream.verify()
            if handoff['case_id'] != self.case_id or handoff['accepted_receipt_sha256'] != self.accepted.receipt_sha256:
                raise ContractError('Scoring handoff identity mismatch')
            package = self.directory/'score_package'
            shutil.copytree(self.prepared.public, package/'public')
            private = package/'private/cases'/self.case_id
            private.mkdir(parents=True)
            for name, sha in contract['private_files'].items():
                prefix = 'cases/' + self.case_id + '/'
                if not name.startswith(prefix): continue
                FileIdentity(name, sha).verify(self.prepared.task_root/'package/private')
                target = private/name[len(prefix):]
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(self.prepared.task_root/'package/private'/name, target)
                FileIdentity(name[len(prefix):], sha).verify(private)
            await self.sandbox.put_directory(package, '/runtime/stage/package', max_bytes=64*GIB)
            await self.sandbox.put_directory(self.upstream.directory/'outputs/captures',
                '/runtime/stage/captures', max_bytes=contract['limits']['capture_bytes'])
            await self.sandbox.put_file(self.upstream.directory/'outputs/failures.json', '/runtime/stage/failures.json')
        self.prepared.verify()
        return allocation

    async def execute(self, seconds):
        config = self.prepared.contract['config']
        if self.stage_id == 'execution':
            argv = ['python3', '/stage/code/'+config['rollout_entry'], '--public', '/public',
                '--submission', '/stage/submission', '--episode', '/stage/episode',
                '--output', '/work/capture', '--seconds', str(max(.001, seconds - 2))]
        else:
            argv = ['python3', '/stage/code/'+config['score_entry'], '--package', '/stage/package',
                '--captures', '/stage/captures', '--output', '/work/results',
                '--execution-failures', '/stage/failures.json']
        result = await self.sandbox.execute(argv, seconds)
        if result.get('cleanup_confirmed') is not True or type(result.get('exit_code')) is not int:
            status = 'unknown'
        elif result.get('error'):
            # Transport/provisioning ambiguity is never converted into candidate zero.
            status = 'infrastructure_error'
        elif result['exit_code'] != 0:
            status = 'candidate_failed' if self.stage_id == 'execution' else 'infrastructure_error'
        else:
            status = 'completed'
        self.outcome = StageExecution(status, result.get('cleanup_confirmed') is True, result)
        return self.outcome

    async def collect(self, destination):
        destination = Path(destination)
        if self.stage_id == 'judge':
            await self.sandbox.get_directory('/workspace/session/work/results', destination,
                max_bytes=self.controls.transfer.max_bytes)
            from caesrbench.tasks.c2_visual.contract import validate_score_report
            validate_score_report(json.loads((destination/'report.json').read_text()), [self.case_id])
            return
        destination.mkdir()
        captures = destination/'captures'; captures.mkdir()
        failures = {}
        if self.outcome.status == 'candidate_failed':
            failures[self.case_id] = 'Submission execution failed'
        else:
            from caesrbench.tasks.c2_visual.session import CAPTURE
            remote = '/workspace/session/harbor-capture'
            contract = self.prepared.contract
            reply = json.loads(await self.sandbox.trusted_exec(['/usr/bin/python3', '-c', CAPTURE, remote,
                json.dumps(contract['config']['capture_files']), str(contract['limits']['capture_bytes'])]))
            if reply.get('valid') is False:
                failures[self.case_id] = 'Submission capture invalid'
            elif reply.get('valid') is True:
                await self.sandbox.get_directory(remote, captures/self.case_id,
                    max_bytes=contract['limits']['capture_bytes'])
            else:
                raise ContractError('Unknown trusted capture response')
        (destination/'failures.json').write_bytes(canonical_bytes(failures))

    async def close(self):
        if self.sandbox is None:
            return {'cleanup_confirmed': True, 'allocated': False}
        clean = await self.sandbox.close()
        return {'cleanup_confirmed': clean is True, 'backend': 'C2ClusterSandbox',
                'stage_id': self.stage_id, 'case_id': self.case_id}


@contextmanager
def _summary_protection(seconds):
    """Interrupt synchronous Linux summary work; preserve any earlier real alarm."""
    if threading.current_thread() is not threading.main_thread():
        raise ContractError('Diagnostic summary protection requires the main thread')
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds <= 0:
        raise ContractError('Positive summary protection required')
    handler = signal.getsignal(signal.SIGALRM)
    remaining, interval = signal.getitimer(signal.ITIMER_REAL)
    started = time.monotonic()
    end = started + seconds
    previous_end = started + remaining if remaining else None

    def schedule():
        due = min(end, previous_end) if previous_end is not None else end
        signal.setitimer(signal.ITIMER_REAL, max(.000001, due-time.monotonic()))

    def alarm(signum, frame):
        nonlocal previous_end
        now = time.monotonic()
        if previous_end is not None and now >= previous_end:
            previous_end = (previous_end + (int((now-previous_end)/interval)+1)*interval) if interval else None
            if callable(handler):
                handler(signum, frame)
            elif handler == signal.SIG_DFL:
                signal.signal(signal.SIGALRM, handler)
                signal.raise_signal(signal.SIGALRM)
        if time.monotonic() >= end:
            raise TimeoutError('Diagnostic summary deadline exceeded')
        schedule()

    signal.signal(signal.SIGALRM, alarm)
    schedule()
    try:
        yield
        if time.monotonic() >= end:
            raise TimeoutError('Diagnostic summary deadline exceeded')
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, handler)
        delay = max(.000001, previous_end-time.monotonic()) if previous_end is not None else 0
        signal.setitimer(signal.ITIMER_REAL, delay, interval if previous_end is not None else 0)


async def _prune_diagnostic_case(case_root, execution, judge, *, cleanup_seconds, diagnostic_plan_sha256):
    """Discard consumed payload copies only after both verified resource releases.

    The original execution receipt stays byte-identical. Its handoff is explicitly
    no longer reusable after payload pruning; the judge report and receipt remain.
    """
    # Judge already consumed the execution payload under the verified handoff.
    # Recheck immutable receipt identity, not the potentially 50 GiB capture.
    FileIdentity('receipt.json', execution.receipt_sha256).verify(execution.directory)
    execution_receipt = json.loads((execution.directory/'receipt.json').read_text())
    judge_receipt = judge.verify()
    if (execution_receipt.get('status') not in ('completed', 'candidate_failed') or
            judge_receipt.get('status') != 'completed'):
        raise ContractError('Diagnostic pruning requires successful stage receipts')
    if (execution_receipt.get('cleanup_confirmed') is not True or
            judge_receipt.get('cleanup_confirmed') is not True):
        raise ContractError('Diagnostic pruning requires both stage cleanups')
    if (execution_receipt.get('stage_id') != 'execution' or judge_receipt.get('stage_id') != 'judge'
            or execution_receipt.get('task_id') != 'D4.1' or judge_receipt.get('task_id') != 'D4.1'
            or judge_receipt.get('upstream_receipt_sha256') != execution.receipt_sha256
            or any(not execution_receipt.get(key) or execution_receipt[key] != judge_receipt.get(key)
                   for key in ('case_id', 'binding_sha256', 'profile_sha256', 'accepted_receipt_sha256'))):
        raise ContractError('Diagnostic pruning requires matching case handoffs')
    root = Path(case_root)
    if execution.directory != root/'execution' or judge.directory != root/'judge':
        raise ContractError('Diagnostic pruning receipt directories differ from case root')
    if any(p.is_symlink() for p in (root, *root.parents)):
        raise ContractError('Linked diagnostic prune root')
    paths = ['execution/outputs']
    for backend_name in ('execution_backend', 'judge_backend'):
        backend_root = root/backend_name
        if backend_root.is_symlink():
            raise ContractError('Linked diagnostic backend root')
        if backend_root.exists():
            # Keep original Pod audit paths for the parent's orphan reconciler.
            # Everything else is task/source/runtime scratch, including archives.
            paths.extend(str(p.relative_to(root)) for p in sorted(backend_root.iterdir()) if p.name != 'backend')
    record = dict(status='pending', diagnostic_plan_sha256=diagnostic_plan_sha256,
        execution_receipt_sha256=execution.receipt_sha256, judge_receipt_sha256=judge.receipt_sha256,
        cleanup_confirmed=True, execution_handoff_reusable=False,
        retained=['execution/receipt.json','judge/receipt.json','judge/outputs',
                  'execution_backend/backend','judge_backend/backend'], removed=[])
    marker = root/'prune.json'
    def write_marker():
        temporary = marker.with_suffix('.tmp')
        temporary.write_bytes(canonical_bytes(record))
        temporary.replace(marker)
    write_marker()
    deadline = time.monotonic()+cleanup_seconds
    # Yield between entries so other live slots keep their deadline/monitor tasks.
    async def remove(path):
        if time.monotonic() >= deadline:
            raise TimeoutError('Diagnostic pruning cleanup deadline exceeded')
        if path.is_symlink() or not path.is_dir():
            path.unlink()
        else:
            for child in path.iterdir():
                await remove(child)
            path.rmdir()
        await asyncio.sleep(0)
    for relative in paths:
        path = root/relative
        if any(p.is_symlink() for p in path.parents if p != root and root in p.parents):
            raise ContractError('Linked diagnostic prune ancestor')
        if path.exists() or path.is_symlink():
            await remove(path)
            record['removed'].append(relative)
            write_marker()
    if time.monotonic() >= deadline:
        raise TimeoutError('Diagnostic pruning cleanup deadline exceeded')
    record['status'] = 'completed'
    write_marker()


async def evaluate_d41(*, prepared: PreparedD41, binding: TaskBinding, profile: TaskProfile,
                       package_root: Path, accepted: AcceptedArtifact, development: ReleasedDevelopment,
                       controls: ControlLimits, output: Path, sandbox_factory=None, diagnostic_plan=None, launch_check=None):
    """Full case-chain slots; scoring never overlaps its own execution allocation.

    Current catalog blockers prevent native dispatch. A complete qualified binding
    must be supplied after coordinator admission; preparation is insufficient.
    """
    if launch_check is not None and not callable(launch_check):
        raise ContractError('Launch check must be callable')
    prepared.verify()
    if diagnostic_plan is None:
        if prepared.contract.get('runtime_ready') is not True or prepared.contract.get('blockers'):
            raise ContractError('D4.1 preparation has not received runtime admission')
        binding.verify_runtime(package_root, profile)
    else:
        from .diagnostics import DiagnosticPlan
        if not isinstance(diagnostic_plan, DiagnosticPlan):
            raise ContractError('Explicit DiagnosticPlan required')
        if sandbox_factory is None and launch_check is None:
            raise ContractError('Native diagnostic evaluation requires launch check')
        diagnostic_plan.verify_inputs(prepared, binding, profile, package_root)
        if not isinstance(controls, ControlLimits) or controls != diagnostic_plan.limits.control_limits():
            raise ContractError('Diagnostic control limits differ from admitted plan')
        binding.validate_identity(profile)
        binding.verify(package_root, profile)
    if (binding.task_id != 'D4.1' or profile.sha256 != prepared.contract['execution']['profile_sha256']
            or tuple(prepared.contract['cases']) != binding.case_ids):
        raise ContractError('D4.1 source/runtime binding mismatch')
    contract = prepared.contract
    validate_d41_binding(prepared, binding)
    development.verify(binding, accepted)
    for case in binding.case_ids:
        relative_path(case)
        if '/' in case:
            raise ContractError('D4.1 case ID must be a single path component')
    output = Path(output)
    if any(p.is_symlink() for p in (output, *output.parents)):
        raise ContractError('Linked output root')
    output.mkdir(parents=True, exist_ok=False)
    if profile.data['topology']['case_chain_slots'] != 2:
        raise ContractError('D4.1 requires two complete case-chain slots')
    selected_cases = diagnostic_plan.selected_case_ids if diagnostic_plan is not None else binding.case_ids
    slots = diagnostic_plan.case_chain_slots if diagnostic_plan is not None else 2
    semaphore = asyncio.Semaphore(slots)
    stopped = asyncio.Event()
    started_cases, skipped_cases = [], []
    def check_stopped():
        if stopped.is_set():
            raise ContractError('Diagnostic allocation stopped after an earlier infrastructure failure')

    async def checked_launch():
        check_stopped()
        if launch_check is not None:
            result = launch_check()
            if inspect.isawaitable(result):
                result = await result
            if result is False:
                raise ContractError('Launch check denied')
        # The permission callback may yield while another stage fails.
        check_stopped()

    stage_launch_check = checked_launch if diagnostic_plan is not None else launch_check
    async def one(case):
        async with semaphore:
            if diagnostic_plan is not None and stopped.is_set():
                skipped_cases.append(case)
                raise ContractError('Diagnostic case not started after an earlier infrastructure failure')
            started_cases.append(case)
            try:
                return await case_chain(case)
            except BaseException:
                if diagnostic_plan is not None:
                    stopped.set()
                raise

    async def case_chain(case):
        common = dict(binding=binding, profile=profile, package_root=package_root, accepted=accepted,
                      case_id=case, controls=controls)
        if diagnostic_plan is not None:
            common['diagnostic_plan'] = diagnostic_plan
            common['_on_failure'] = stopped.set
        execution = await run_stage(**common, stage_id='execution', development=development,
            destination=output/case/'execution', factory=lambda: D41Backend(prepared, accepted,
            stage_id='execution', case_id=case, directory=output/case/'execution_backend',
            controls=controls, sandbox_factory=sandbox_factory, launch_check=stage_launch_check))
        if diagnostic_plan is not None:
            check_stopped()
        judge = await run_stage(**common, stage_id='judge', upstream=execution,
            destination=output/case/'judge', factory=lambda: D41Backend(prepared, accepted,
            stage_id='judge', case_id=case, directory=output/case/'judge_backend', controls=controls,
            upstream=execution, sandbox_factory=sandbox_factory, launch_check=stage_launch_check))
        judge.verify()
        report = json.loads((judge.directory/'outputs/report.json').read_text())
        if diagnostic_plan is not None:
            await _prune_diagnostic_case(output/case, execution, judge,
                cleanup_seconds=controls.cleanup_seconds, diagnostic_plan_sha256=diagnostic_plan.sha256)
        return report, judge
    # Await every active case's cleanup, even when another case fails.
    outcomes = await asyncio.gather(*(one(case) for case in selected_cases), return_exceptions=True)
    def summarize():
        errors = [type(r).__name__ for r in outcomes if isinstance(r, BaseException)]
        if errors:
            (output/'incomplete.json').write_bytes(canonical_bytes({'status': 'infrastructure_error',
                'errors': errors, 'primary_score': None, 'accepted_receipt_sha256': accepted.receipt_sha256,
                'started_case_ids': started_cases, 'skipped_case_ids': skipped_cases}))
            raise ContractError('D4.1 incomplete; no primary score')
        rows, lifecycle = [], {}
        for case, (report, handoff) in zip(selected_cases, outcomes):
            rows.extend(report['cases'])
            lifecycle[case] = dict(status='evaluated', cleanup_confirmed=True,
                evidence=[{'receipt_sha256': handoff.receipt_sha256}])
        if diagnostic_plan is not None:
            final = dict(task='D4.1', status='diagnostic_completed', diagnostic_only=True,
                primary_score=None, qualification_passed=False, diagnostic_plan_sha256=diagnostic_plan.sha256,
                official_case_ids=list(binding.case_ids), selected_case_ids=list(selected_cases),
                case_chain_slots=slots, cases=rows, case_lifecycle=lifecycle,
                case_reports={case:report for case,(report,_) in zip(selected_cases,outcomes)})
        else:
            from .tasks.d4 import gate_native_report
            final = gate_native_report('D4.1', {'task': 'D4.1', 'status': 'evaluated', 'cases': rows},
                                       prepared.contract['corpus'], case_lifecycle=lifecycle)
        final['binding_sha256'] = binding.sha256
        final['accepted_receipt_sha256'] = accepted.receipt_sha256
        (output/'report.json').write_bytes(canonical_bytes(final))
        return final
    if diagnostic_plan is not None:
        with _summary_protection(diagnostic_plan.limits.summary_seconds):
            return summarize()
    return summarize()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-root', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args(argv)
    prepared = prepare_d41(args.source_root, args.output, load_profiles(revision='round2')['D4.1'])
    prepared.verify()
    print(json.dumps({'task_id': 'D4.1', 'public': str(prepared.public),
                      'execution_contract': str(prepared.contract_path), 'runtime_ready': False,
                      'blockers': prepared.contract['blockers']}, indent=2))


if __name__ == '__main__':
    main()
