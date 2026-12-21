"""Explicit D4.3 batch protocol: one serial execution lease, one batch judge.

A batch is never represented by twelve independently released
StageHandoffs; StageInvocation.case_key=None retains its ordinary broadcast
meaning outside this explicitly typed plan. Native diagnostics require the typed,
independently supervised D4.3 provider.
"""
from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
import hashlib
import json
import math
from pathlib import Path
import shutil
import time

from .adapters import StageInvocation
from .artifact_admission import ArtifactAdmission
from .artifact_data import plan_data
from .artifact_groups import LeaseIdentity, LeaseRelease, invocation_data, _trusted, _write
from .budgets import Deadline
from .lifecycle import TransferProtection, _walk
from .pipeline import StageExecution, StageFailure, StageHandoff
from .schema import ContractError, FileIdentity, canonical_bytes, digest


def _time(record, name):
    value = record.get(name)
    if type(value) not in (int,float) or not math.isfinite(value):
        raise ContractError('Batch receipt requires finite activity timestamps')
    return value


@dataclass(frozen=True)
class BatchPlan:
    executions: tuple[StageInvocation, ...]
    judge: StageInvocation
    judge_job: dict
    batch_seconds: int = 2280

    def identity(self, binding, profile, accepted, backend_id):
        self.validate(binding, profile)
        return dict(schema='harbor-d43-batch-plan-v1', binding_sha256=binding.sha256,
            profile_sha256=profile.sha256, accepted_receipt_sha256=accepted.receipt_sha256,
            backend_id=backend_id, batch_seconds=self.batch_seconds,
            executions=[dict(case_id=i.case_key, **invocation_data(i)) for i in self.executions],
            judge=invocation_data(self.judge), judge_job=self.judge_job)

    def validate(self, binding, profile):
        binding.validate_identity(profile)
        if (not isinstance(self.executions,tuple) or any(not isinstance(i,StageInvocation) for i in self.executions)
                or not isinstance(self.judge,StageInvocation) or not isinstance(self.judge_job,dict)):
            raise ContractError('Typed immutable batch invocations and explicit judge metadata required')
        stages = {s.stage_id:s for s in profile.stages}
        if (binding.task_id != 'D4.3' or len(binding.case_ids) != 12
                or not isinstance(self.executions, tuple)
                or tuple(i.case_key for i in self.executions) != binding.case_ids
                or self.batch_seconds != 2280
                or stages['execution'].data.get('batch_seconds') != 2280
                or stages['execution'].data.get('batch_cases') != 12
                or stages['execution'].data['active_seconds'] != 180
                or stages['judge'].data['active_seconds'] != 300
                or self.judge.stage_id != 'judge' or self.judge.case_key is not None):
            raise ContractError('Explicit original D4.3 twelve-case batch topology required')
        job = self.judge_job
        if (set(job) != {'names','expected_cases','case_groups','tail_fraction'}
                or job['names'] != list(binding.case_ids) or job['expected_cases'] != list(binding.case_ids)):
            raise ContractError('Batch judge job must bind the complete ordered original corpus')
        identities = {f.path:f for f in (*binding.public_files,*binding.private_files,*binding.runtime_files)}
        for call in (*self.executions, self.judge):
            if (not isinstance(call, StageInvocation) or not call.argv
                    or any(not isinstance(a,str) or not a for a in call.argv)
                    or call.stage_id != ('judge' if call is self.judge else 'execution')
                    or any(identities.get(f.path) != f or f.path not in binding.stage_inputs[call.stage_id]
                           for f in call.inputs)):
                raise ContractError('Batch invocation differs from its bound stage allowlist')
            if call.data_plan is None:
                raise ContractError('Batch requires explicit static/accepted guest projection')
            plan_data(call.data_plan)
            selected = {f.path for f in call.inputs}
            if any(i.source == 'stage' or i.source == 'static' and i.path not in selected
                   or call is self.judge and i.source != 'static' for i in call.data_plan.inputs):
                raise ContractError('Batch dynamic captures require the released batch projection')
        canonical_bytes(job)


@dataclass(frozen=True)
class BatchHandoff:
    directory: Path
    receipt_sha256: str

    def verify(self):
        value = StageHandoff(self.directory,self.receipt_sha256).verify()
        release = value.get('release',{})
        if (value.get('schema') != 'harbor-d43-batch-handoff-v1' or value.get('task_id') != 'D4.3'
                or value.get('scope') not in ('model_free_fixture','cluster_diagnostic') or value.get('production_wired') is not False
                or value.get('primary_score') is not None or len(value.get('case_ids',[])) != 12
                or len(set(value['case_ids'])) != 12 or 'case_id' in value
                or release.get('lease_id') != value.get('lease',{}).get('lease_id')
                or release.get('resource_released') is not True or release.get('processes_stopped') is not True
                or value.get('release_task_terminated') is not True):
            raise ContractError('Batch handoff is not a released complete original lease')
        if value['scope']=='cluster_diagnostic':
            from .d43_native_owner import validate_release
            scope=value.get('native_owner_scope_sha256')
            FileIdentity('owner-scope.json',scope)
            if release.get('evidence',{}).get('recording_only') is not False:
                raise ContractError('Native batch cannot consume recording release evidence')
            validate_release(release.get('evidence',{}).get('independent_owner'),
                stage=value['stage_id'],lease_id=value['lease']['lease_id'],
                scope_sha256=scope,admission_sha256=value['admission_sha256'],require_success=True)
        if value['lease'].get('resource_request_sha256') != digest(value.get('resource_request')):
            raise ContractError('Batch resource request differs from allocation identity')
        budget_started = _time(value,'budget_started_monotonic')
        deadline = _time(value,'deadline_monotonic')
        if value['stage_id'] == 'execution':
            members = value.get('members',[])
            if (value.get('active_seconds') != 180 or value.get('batch_seconds') != 2280
                    or deadline != budget_started+2280
                    or [m['case_id'] for m in members] != value['case_ids']):
                raise ContractError('Batch member coverage/order differs from its official corpus')
            previous_finish = budget_started
            for m in members:
                started,finished,effective,collected = (_time(m,name) for name in (
                    'started_monotonic','finished_monotonic','effective_deadline_monotonic','collected_monotonic'))
                if (m['lease_id'] != release['lease_id'] or m['status'] not in ('completed','candidate_failed')
                        or m['process_cleanup_confirmed'] is not True
                        or not previous_finish <= started <= finished < effective
                        or effective != min(started+180,deadline)
                        or not finished <= collected < deadline):
                    raise ContractError('Batch member lease/activity/termination differs')
                previous_finish = collected
                prefix = m['case_id']+'/'
                if m['outputs'] != {p[len(prefix):]:sha for p,sha in value['outputs'].items() if p.startswith(prefix)}:
                    raise ContractError('Batch member capture identity differs from released inventory')
                if m['outputs_metadata'] != {p[len(prefix):]:item for p,item in value['outputs_metadata'].items() if p.startswith(prefix)}:
                    raise ContractError('Batch member capture metadata changed before release')
            if (_time(value,'finished_monotonic') != previous_finish
                    or deadline > members[0]['started_monotonic']+2280):
                raise ContractError('Batch total interval exceeds its original deadline')
        elif value['stage_id'] != 'judge' or value['status'] != 'completed':
            raise ContractError('Batch judge must be completed')
        else:
            started,finished,effective = (_time(value,name) for name in (
                'started_monotonic','finished_monotonic','effective_deadline_monotonic'))
            if (value.get('active_seconds') != 300 or deadline != budget_started+300
                    or not budget_started <= started <= finished < effective
                    or effective != min(started+300,deadline) or value.get('process_cleanup_confirmed') is not True):
                raise ContractError('Batch judge activity exceeds its original 300-second deadline')
        return value


@dataclass(frozen=True)
class BatchJudgeInputs:
    execution: BatchHandoff
    job_json: bytes
    captures: tuple[dict, ...]

    def verify(self):
        record = self.execution.verify()
        job = json.loads(self.job_json)
        if (job['names'] != record['case_ids'] or job['expected_cases'] != record['case_ids']
                or job['failures'] != record['capture_failures']):
            raise ContractError('Judge job differs from the released batch')
        expected = tuple(dict(case_id=m['case_id'], root=str(self.execution.directory/'outputs'/m['case_id']),
            guest_path='/stage/score_inputs/'+m['case_id'], files=m['outputs']) for m in record['members'])
        if self.captures != expected:
            raise ContractError('Judge capture projection differs from released batch files')
        return job


@dataclass(frozen=True)
class BatchResult:
    directory: Path
    execution: BatchHandoff
    judge: BatchHandoff
    reports: dict
    lifecycle: dict
    decoded: dict


async def _drain(task):
    """Do not detach a cancellation-suppressing trusted recording callback."""
    while not task.done():
        try: await asyncio.shield(task)
        except asyncio.CancelledError: pass
        except BaseException: break
    if not task.cancelled(): task.exception()


async def _bounded(operation, seconds, clock):
    if seconds <= 0:
        operation.close()
        raise TimeoutError('Batch fixed deadline exhausted')
    end = clock()+seconds
    task = asyncio.create_task(operation)
    try:
        value = await asyncio.wait_for(asyncio.shield(task),seconds)
        if clock() >= end: raise TimeoutError('Batch operation completed after its fixed allowance')
        return value
    except BaseException:
        if not task.done(): task.cancel()
        await _drain(task)
        raise


async def _release(backend, lease, controls, folder):
    task = asyncio.create_task(backend.release(lease))
    end = time.monotonic()+controls.cleanup_seconds
    try:
        async with asyncio.timeout(controls.cleanup_seconds):
            value = await asyncio.shield(task)
        if time.monotonic() >= end: raise TimeoutError('Batch cleanup exceeded original deadline')
        if (not isinstance(value,LeaseRelease) or lease is None or value.lease_id != lease.lease_id
                or not value.resource_released or not value.processes_stopped):
            raise ContractError('Batch lease release/process termination unconfirmed')
        return asdict(value)
    except BaseException:
        if not task.done():
            task.cancel()
            try: _write(folder/'cleanup-pending.json',dict(cleanup_confirmed=False,release_task_terminated=False))
            except OSError: pass
        await _drain(task)
        raise


def _check_capture(outcome, call, outputs):
    failures = outcome.evidence.get('capture_failures')
    if (not isinstance(failures,dict) or not set(failures) <= {call.case_key}
            or any(not isinstance(v,str) or not v for v in failures.values())
            or outcome.status == 'candidate_failed' and call.case_key not in failures):
        raise ContractError('Batch requires explicit trusted per-case capture failure evidence')
    required = call.expected_outputs if outcome.status == 'completed' else call.failure_outputs
    if required is None: required = call.expected_outputs
    if set(outputs)-set(call.expected_outputs):
        raise ContractError('Undeclared batch capture could overwrite trusted judge inputs')
    if any(name not in outputs for name in required):
        raise ContractError('Batch member is missing required capture')
    return failures


def read_batch_reports(execution, judge, *, binding, profile, accepted, development, admission):
    """Read original report bytes before any prune, without fabricated case receipts."""
    binding.validate_identity(profile)
    acceptance = accepted.verify()
    if (acceptance['task_id'],acceptance['binding_sha256'],acceptance['profile_sha256']) != (
            binding.task_id,binding.sha256,profile.sha256):
        raise ContractError('Batch reader accepted identity differs')
    er,jr = execution.verify(),judge.verify()
    development.verify(binding,accepted)
    if not isinstance(admission,ArtifactAdmission):
        raise ContractError('Batch reader requires the original explicit admission')
    admission.validate(binding,profile)
    if (admission.selected_case_ids != binding.case_ids or admission.data['scope'] not in ('model_free_fixture','cluster_diagnostic')
            or admission.data['case_chain_slots'] != 1):
        raise ContractError('Batch reader admission does not bind the original full-corpus scope')
    stages = {s.stage_id:s for s in profile.stages}
    for record in (er,jr):
        expected = dict(task_id=binding.task_id,binding_sha256=binding.sha256,profile_sha256=profile.sha256,
            accepted_receipt_sha256=accepted.receipt_sha256,case_ids=list(binding.case_ids),
            admission_sha256=admission.sha256,invocation_sha256=admission.data['invocation_sha256'],
            scope=admission.data['scope'],
            development_cleanup=development.cleanup,development_sha256=digest(asdict(development)))
        if any(record.get(k) != v for k,v in expected.items()):
            raise ContractError('Batch reader task/acceptance/corpus identity differs')
        stage = stages[record['stage_id']]
        if (record['resource_request'] != stage.resource_request()
                or record['active_seconds'] != stage.data['active_seconds']
                or record['stage_id']=='execution' and record['batch_seconds'] != stage.data.get('batch_seconds')):
            raise ContractError('Batch reader resources or activity differ from original profile')
    if (er.get('upstream_receipt_sha256') is not None or jr.get('upstream_receipt_sha256') != execution.receipt_sha256
            or jr['invocation_sha256'] != er['invocation_sha256']
            or jr['lease']['lease_id'] == er['lease']['lease_id']):
        raise ContractError('Batch judge needs its exact released predecessor and fresh lease')
    if set(jr['outputs']) != {'report.json'}:
        raise ContractError('Batch judge must supply the original report.json only')
    raw = (judge.directory/'outputs/report.json').read_bytes()
    if len(raw) > 16*1024**2 or hashlib.sha256(raw).hexdigest() != jr['outputs']['report.json']:
        raise ContractError('Batch report exceeds original bound or changed during read')
    def pairs(rows):
        result = {}
        for key,value in rows:
            if key in result: raise ContractError('Duplicate native batch JSON key')
            result[key] = value
        return result
    report = json.loads(raw,object_pairs_hook=pairs)
    canonical_bytes(report)
    if not isinstance(report,dict): raise ContractError('Original batch report must be an object')
    lifecycle = dict(schema='harbor-d43-batch-lifecycle-v1',**{k:er[k] for k in (
        'task_id','binding_sha256','profile_sha256','accepted_receipt_sha256','case_ids')},
        cleanup_confirmed=True,development_cleanup=development.cleanup,
        execution=er,judge=jr,execution_receipt_sha256=execution.receipt_sha256,judge_receipt_sha256=judge.receipt_sha256,
        primary_score=None,production_wired=False,scope=admission.data['scope'],
        admission_sha256=admission.sha256)
    if admission.data['scope']=='cluster_diagnostic':
        if er['native_owner_scope_sha256']!=jr['native_owner_scope_sha256']:
            raise ContractError('Native batch owner changed between execution and judge')
        lifecycle['native_owner_scope_sha256']=er['native_owner_scope_sha256']
    return {'report.json':report},lifecycle


async def run_artifact_batch(*, adapter, plan, binding, profile, accepted, development,
        package_root, destination, controls, admission, backend_id, execution_backend,
        judge_backend_factory, mode='unwired', prune=True, clock=time.monotonic, wall_clock=time.time):
    """Execute one explicit recording or independently supervised native batch.

    Both backends use GroupBackend's allocate/setup/execute_member/collect_member/
    release protocol. Execution receives upstream=None. The sole judge receives
    BatchJudgeInputs, whose immutable job.json goes to /stage/score_inputs/job.json
    and whose captures share the original per-case score_inputs directories.
    Static inputs remain in the invocation's StageDataPlan.
    """
    if mode=='cluster_diagnostic':
        from .d43_native import D43NativeBackend, D43NativeProvider
        if (type(execution_backend) is not D43NativeBackend or execution_backend.recording_only
                or execution_backend.provider.admission is not admission
                or getattr(judge_backend_factory,'__self__',None) is not execution_backend.provider
                or getattr(judge_backend_factory,'__func__',None) is not D43NativeProvider.judge
                or clock is not time.monotonic or wall_clock is not time.time):
            raise ContractError('Typed independently supervised native batch provider required')
    elif mode!='model_free_fixture' or getattr(execution_backend,'recording_only',None) is not True:
        raise ContractError('Explicit recording or supervised native diagnostic batch required')
    if not isinstance(plan,BatchPlan) or not isinstance(admission,ArtifactAdmission):
        raise ContractError('Explicit batch plan and finite admission required')
    plan.validate(binding,profile)
    plan_identity = plan.identity(binding,profile,accepted,backend_id)
    admitted_sha = digest(plan_identity)
    admission.validate(binding,profile,controls)
    if (admission.data['invocation_sha256'] != admitted_sha or admission.selected_case_ids != binding.case_ids
            or admission.data['case_chain_slots'] != 1):
        raise ContractError('Batch admission must bind this single-lease full-corpus plan')
    destination = _trusted(destination)
    package_root = _trusted(package_root)
    if destination.exists(): raise ContractError('Batch requires a fresh controller destination')
    stages = {s.stage_id:s for s in profile.stages}
    def verify():
        admission.check_allocation(backend_id=backend_id,scope=mode,now=wall_clock())
        if digest(plan.identity(binding,profile,accepted,backend_id)) != admitted_sha:
            raise ContractError('Batch plan changed after admission')
        binding.verify(package_root,profile)
        r = accepted.verify()
        if (r['task_id'],r['binding_sha256'],r['profile_sha256']) != (binding.task_id,binding.sha256,profile.sha256):
            raise ContractError('Batch acceptance differs from binding')
        development.verify(binding,accepted)
        if digest(adapter.batch_plan(binding,r).identity(binding,profile,accepted,backend_id)) != admitted_sha:
            raise ContractError('Batch differs from the task adapter original plan')
    verify()
    destination.mkdir(parents=True)
    handoffs = []
    try:
        for stage_id in ('execution','judge'):
            verify()
            projection = None
            if stage_id == 'judge':
                execution = handoffs[0]
                er = execution.verify()
                projection = BatchJudgeInputs(execution,canonical_bytes(dict(plan.judge_job,failures=er['capture_failures'])),
                    tuple(dict(case_id=m['case_id'],root=str(execution.directory/'outputs'/m['case_id']),
                        guest_path='/stage/score_inputs/'+m['case_id'],files=m['outputs']) for m in er['members']))
                projection.verify()
                backend = judge_backend_factory(projection)
            else: backend = execution_backend
            if mode=='cluster_diagnostic':
                if (type(backend) is not D43NativeBackend or backend.recording_only
                        or backend.provider is not execution_backend.provider):
                    raise ContractError('Native batch judge provider identity changed')
            elif getattr(backend,'recording_only',None) is not True:
                raise ContractError('Recording batch judge requires recording-only transport')
            folder = destination/stage_id; folder.mkdir()
            (folder/'outputs').mkdir()
            lease = None
            release = None
            error = None
            record = dict(schema='harbor-d43-batch-handoff-v1',task_id=binding.task_id,
                binding_sha256=binding.sha256,profile_sha256=profile.sha256,
                accepted_receipt_sha256=accepted.receipt_sha256,case_ids=list(binding.case_ids),stage_id=stage_id,
                scope=mode,production_wired=False,primary_score=None,admission_sha256=admission.sha256,
                invocation_sha256=admitted_sha,upstream_receipt_sha256=handoffs[-1].receipt_sha256 if handoffs else None,
                resource_request=stages[stage_id].resource_request(),transfer_protection=controls.transfer.to_dict(),
                active_seconds=stages[stage_id].data['active_seconds'],
                development_cleanup=json.loads(canonical_bytes(development.cleanup)),
                development_sha256=digest(asdict(development)),
                status='infrastructure_error',members=[],capture_failures={})
            if mode=='cluster_diagnostic':
                record['native_owner_scope_sha256']=backend.provider.owner.scope_sha256
            try:
                verify()
                if controls.pod_create_seconds is None:
                    lease = await _bounded(backend.allocate(),controls.queue_seconds,clock)
                else:
                    from caesrbench.runtime.allocation_timing import allocation_scope
                    async with allocation_scope(controls,clock=clock):
                        lease = await backend.allocate()
                if (not isinstance(lease,LeaseIdentity) or lease.resource_request_sha256 != digest(stages[stage_id].resource_request())
                        or handoffs and lease.lease_id == handoffs[0].verify()['lease']['lease_id']):
                    raise ContractError('Batch allocation resource identity or fresh judge lease differs')
                record['lease'] = asdict(lease)
                record['setup'] = await _bounded(backend.setup(lease),controls.setup_seconds,clock)
                verify()
                record['budget_started_monotonic'] = clock()
                deadline = Deadline.start(plan.batch_seconds if stage_id == 'execution' else 300,
                                          now=record['budget_started_monotonic'])
                record['deadline_monotonic'] = deadline.end
                hook=getattr(backend,'bind_activity_deadline',None)
                if callable(hook):hook(record['budget_started_monotonic'],deadline.end)
                if stage_id=='execution':record['batch_seconds'] = plan.batch_seconds
                calls = plan.executions if stage_id == 'execution' else (plan.judge,)
                for call in calls:
                    verify()
                    if projection: projection.verify()
                    start = clock();effective = min(start+stages[stage_id].data['active_seconds'],deadline.end)
                    seconds = effective-start
                    hook=getattr(backend,'bind_member_deadline',None)
                    if callable(hook):hook(call,start,effective)
                    outcome = await _bounded(backend.execute_member(call,lease,seconds,upstream=projection),seconds,clock)
                    finish = clock()
                    if (not isinstance(outcome,StageExecution) or not outcome.process_cleanup_confirmed
                            or outcome.status not in (('completed','candidate_failed') if stage_id=='execution' else ('completed',))):
                        raise ContractError('Batch execution infrastructure or termination failure')
                    if stage_id=='judge':
                        hook=getattr(backend,'finish_activity_budget',None)
                        if callable(hook):hook(finish)
                    target = folder/'outputs'/call.case_key if stage_id=='execution' else folder/'collected'
                    await _bounded(backend.collect_member(call,lease,target),controls.transfer_seconds,clock)
                    metadata = {}
                    outputs = _walk(target,max_bytes=8*1024**2 if stage_id=='execution' else 16*1024**2,
                                    max_entries=None,protection=controls.transfer,metadata=metadata)
                    for name in outputs: (target/name).chmod(0o444 | metadata[name]['executable_bits'])
                    if stage_id == 'execution':
                        record['capture_failures'].update(_check_capture(outcome,call,outputs))
                        if clock() >= deadline.end: raise TimeoutError('Batch collection exhausted original fixed batch deadline')
                        record['members'].append(dict(case_id=call.case_key,lease_id=lease.lease_id,
                            status=outcome.status,process_cleanup_confirmed=True,outputs=outputs,outputs_metadata=metadata,
                            execution_evidence=outcome.evidence,started_monotonic=start,finished_monotonic=finish,
                            effective_deadline_monotonic=effective,collected_monotonic=clock()))
                        record['finished_monotonic'] = record['members'][-1]['collected_monotonic']
                    else:
                        record.update(started_monotonic=start,finished_monotonic=finish,effective_deadline_monotonic=effective,
                                      process_cleanup_confirmed=True)
                        if set(outputs) != {'report.json'}: raise ContractError('Original batch judge report missing')
                        (target/'report.json').rename(folder/'outputs/report.json');target.rmdir()
                if stage_id=='execution':
                    hook=getattr(backend,'finish_activity_budget',None)
                    if callable(hook):hook(record['finished_monotonic'])
                record['status'] = 'completed'
            except BaseException as exc: error = exc
            finally:
                try: release = await _release(backend,lease,controls,folder)
                except BaseException as exc:
                    if error is None or isinstance(exc,asyncio.CancelledError): error = exc
            if error is not None:
                _write(folder/'failure.json',dict(status='cancelled' if isinstance(error,asyncio.CancelledError) else 'infrastructure_error',
                    error_type=type(error).__name__,cleanup_confirmed=release is not None,release=release,primary_score=None))
                raise error
            verify()
            metadata = {}
            record['outputs'] = _walk(folder/'outputs',max_bytes=controls.controller_storage_bytes,
                max_entries=None,protection=controls.transfer,metadata=metadata)
            record.update(outputs_metadata=metadata,release=release,release_task_terminated=True,cleanup_confirmed=True)
            handoff = BatchHandoff(folder,_write(folder/'receipt.json',record))
            handoff.verify();handoffs.append(handoff)
        reports,lifecycle = read_batch_reports(*handoffs,binding=binding,profile=profile,accepted=accepted,
                                               development=development,admission=admission)
        decoded = adapter.decode_batch_result(binding,reports,lifecycle,
            **({'admission':admission} if mode=='cluster_diagnostic' else {}))
        if set(decoded) != set(binding.case_ids): raise ContractError('Batch decoder must retain all original cases')
        _write(destination/'report.json',dict(scope=mode,production_wired=False,qualification=False,primary_score=None,
            reports=reports,lifecycle=lifecycle,cases={k:v.data for k,v in decoded.items()}))
        if prune:
            # Decoder/reader have consumed authenticated bytes before deletion.
            handoffs[0].verify()
            shutil.rmtree(handoffs[0].directory/'outputs')
            _write(destination/'prune.json',dict(status='completed',execution_receipt_sha256=handoffs[0].receipt_sha256,
                judge_receipt_sha256=handoffs[1].receipt_sha256,decoded_before_prune=True))
        return BatchResult(destination,*handoffs,reports,lifecycle,decoded)
    except BaseException as exc:
        _write(destination/'incomplete.json',dict(status='cancelled' if isinstance(exc,asyncio.CancelledError) else 'infrastructure_error',
            error_type=type(exc).__name__,primary_score=None,production_wired=False))
        if isinstance(exc,asyncio.CancelledError): raise
        raise StageFailure('Batch incomplete; no candidate score is inferred',dict(primary_score=None,error_type=type(exc).__name__)) from exc
