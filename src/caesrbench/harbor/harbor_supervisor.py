"""Bounded local supervisor and independent recovery for Harbor artifact trials.

Only trusted controller code runs locally. Candidate programs remain in native
task Pods. This reuses the diagnostic controller's sampled protections, not a
cgroup or hard filesystem quota. No model or default allocation authority.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import resource
import signal
import sys
import time

from .schema import ContractError, canonical_bytes, digest, relative_path

SPEC_NAME = 'harbor_supervisor.json'
GENERIC_SCHEMA = 'harbor-artifact-supervisor-v2'
_PROOF_KEYS = {
    'scope': frozenset(('schema','launch_identity','claim','approval_identity','root','limits','case_stage_layout')),
    'process_presence': frozenset(('worker','parent')),
    'live': frozenset(('started_parent_pid','monitored_parent_pid','monitored_worker_pid',
        'monitored_worker_start','worker_ppid','worker_pgrp','worker_session','started_workdir',
        'current_workdir','started_limits','monitored_spec_sha','started_spec_sha','argv_sha',
        'worker_argv','cpu_affinity','cpu_count','address_space_rlimit','file_size_rlimit')),
}


class WorkerProofError(ContractError):
    """Static predicates and optional bounded CPU masks; never credentials."""
    def __init__(self, phase, failures):
        if phase not in _PROOF_KEYS or not set(failures) <= _PROOF_KEYS[phase]:
            raise ContractError('Unknown internal supervisor proof predicate')
        self.error_code = 'harbor_worker_proof.'+phase
        self.failed_predicates = tuple(failures)
        super().__init__(self.error_code+': '+','.join(self.failed_predicates))


def _require_worker_checks(phase, checks, *, cpu_affinity=None):
    failures = tuple(name for name, passed in checks.items() if not passed)
    if failures:
        error = WorkerProofError(phase,failures)
        if 'cpu_affinity' in failures and cpu_affinity is not None:
            error.cpu_affinity = cpu_affinity
            # Harbor serializes its own exception chain before the outer worker
            # can inspect it. Include only this bounded CPU observation there.
            error.args = (str(error)+'; cpu_affinity='+json.dumps(cpu_affinity,separators=(',', ':')),)
        raise error


def safe_worker_error(error):
    """Bounded trusted frame identifiers, without exception payload or locals."""
    frames = []
    current = error.__traceback__
    while current is not None:
        frame = current.tb_frame
        module = frame.f_globals.get('__name__','')
        if (module == '__main__' and frame.f_code.co_filename.endswith('/harbor_supervisor.py')
                or module.startswith(('caesrbench.','harbor.'))):
            frames.append(dict(module='caesrbench.harbor.harbor_supervisor' if module=='__main__' else module,
                function=frame.f_code.co_name,line=current.tb_lineno))
        current = current.tb_next
    frames = frames[-16:]
    result = dict(error_type=type(error).__name__,frames=frames,
        error_code='harbor_worker_exception.'+digest(dict(type=type(error).__name__,frames=frames))[:16])
    # The script entry and imported module can define distinct class objects.
    # Match this known source/type, not an arbitrary exception's attributes.
    if (type(error).__name__ == 'WorkerProofError' and type(error).__module__ in
            ('__main__','caesrbench.harbor.harbor_supervisor')):
        result.update(error_code=error.error_code,failed_predicates=list(error.failed_predicates))
        if hasattr(error,'cpu_affinity'): result['cpu_affinity'] = error.cpu_affinity
    return result


def _read(path):
    path = _root(path)
    if not path.is_file() or path.stat().st_size > 4*1024**2:
        raise ContractError('Bounded regular controller receipt required')
    with path.open('rb') as stream: raw = stream.read(4*1024**2+1)
    if len(raw) > 4*1024**2: raise ContractError('Oversized controller receipt')
    def pairs(rows):
        value = {}
        for key,item in rows:
            if key in value: raise ContractError('Duplicate receipt JSON key')
            value[key] = item
        return value
    value = json.loads(raw,object_pairs_hook=pairs)
    canonical_bytes(value)
    if not isinstance(value,dict): raise ContractError('Controller receipt must be an object')
    return value


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _write(path, value):
    from .diagnostic_controller import _write_json
    _write_json(Path(path), value)


def _root(value):
    path = Path(value).absolute()
    if '..' in path.parts or any(p.is_symlink() for p in (path, *path.parents)):
        raise ContractError('Supervisor root requires trusted unlinked ancestors')
    return path


def audit_directories(root, case_stages):
    """Exact controller audit namespace, never recursive discovery."""
    root = _root(root)
    if not isinstance(case_stages, (list, tuple)) or not case_stages:
        raise ContractError('Explicit nonempty admitted case/stage layout required')
    if any(not isinstance(pair,(list,tuple)) or len(pair)!=2 for pair in case_stages):
        raise ContractError('Exact case and stage pair required')
    for pair in case_stages:
        for component in pair:
            relative_path(component)
            if '/' in component:
                raise ContractError('Audit case/stage must be single components')
    development = any(pair[1]=='development' for pair in case_stages)
    if development:
        rows=list(map(list,case_stages))
        if rows!=[['D2.1','development'],['D2.1','judge']]:
            from .artifact_development_recipe import validate_layout
            validate_layout(rows[0][0],rows)
    result = []
    for pair in case_stages:
        if development and pair[1]=='development':
            path = root/'development-backend/backend'
        else:
            trial = 'development' if development else 'artifact'
            path = root/('trials/'+trial+'/verifier/artifact')/pair[0]/(pair[1]+'_backend')/'backend'
        if any(p.is_symlink() for p in (path, *path.parents)):
            raise ContractError('Linked controller audit directory')
        result.append(path)
    if len(set(result)) != len(result): raise ContractError('Duplicate audit stage')
    return tuple(result)


def limits_for(job):
    from .diagnostics import DiagnosticLimits
    c = job.controls
    return DiagnosticLimits(queue_seconds=c.queue_seconds, pod_create_seconds=c.pod_create_seconds, setup_seconds=c.setup_seconds,
        transfer_seconds=c.transfer_seconds, cleanup_seconds=c.cleanup_seconds,
        summary_seconds=120, controller_cpu=c.controller_cpu,
        controller_memory_mib=c.controller_memory_mib, controller_storage_bytes=c.controller_storage_bytes,
        transfer_max_bytes=c.transfer.max_bytes, transfer_max_entries=c.transfer.max_entries,
        transfer_max_metadata_bytes=c.transfer.max_metadata_bytes)


def layout_for(job):
    from .development_run import DevelopmentJob
    if isinstance(job,DevelopmentJob):
        job.check()
        from .artifact_development_backend import ArtifactDevelopmentFactory
        if type(job.backend_factory) is ArtifactDevelopmentFactory:
            job.backend_factory.verify_job(job)
            from .artifact_development_recipe import validate_layout
            rows=job.backend_factory.layout
            validate_layout(job.binding.task_id,rows)
            return rows
        from .d54_development_backend import D54DevelopmentFactory
        if type(job.backend_factory) is D54DevelopmentFactory:
            job.backend_factory.verify_job(job)
            return job.backend_factory.layout
        from .d43_development import D43DevelopmentFactory
        if type(job.backend_factory) is D43DevelopmentFactory:
            job.backend_factory.verify_job(job)
            return job.backend_factory.layout
        from .d52_development import D52DevelopmentFactory
        if type(job.backend_factory) is D52DevelopmentFactory:
            job.backend_factory.verify_job(job)
            return job.backend_factory.layout
        from .d55_development import D55DevelopmentFactory
        if type(job.backend_factory) is D55DevelopmentFactory:
            job.backend_factory.verify_job(job)
            return job.backend_factory.layout
        if job.binding.task_id!='D2.1' or job.case_ids!=('D2.1',):
            raise ContractError('Only the exact D2.1 development supervisor layout is implemented')
        return [['D2.1','development'],['D2.1','judge']]
    from .artifact import invocation_plan
    registration = job.registry.resolve(job.binding)
    resume = registration.execution_resume
    if resume is not None:
        from .artifact_resume import CompletedExecutionResume
        if (not isinstance(resume,CompletedExecutionResume)
                or job.binding.task_id not in ('D4.1','D4.2')
                or registration.scope != 'cluster_diagnostic'
                or tuple(job.admission.selected_case_ids) != (resume.data['case_id'],)):
            raise ContractError('Supervisor requires the exact registered single-case D4 execution resume')
    rows = invocation_plan(registration, job.accepted)['rows']
    return [[row['case_id'], row['stage_id']] for row in rows
            if row['case_id'] in job.admission.selected_case_ids
            and (resume is None or row['stage_id']=='judge')]


def wall_seconds(job, approval, *, now=None):
    now = time.time() if now is None else now
    if approval['expires_at'] <= now: raise ContractError('Approval expired before supervisor start')
    stages = {stage for _, stage in layout_for(job)}
    from .development_run import DevelopmentJob
    profile = job.profile if isinstance(job,DevelopmentJob) else job.registry.resolve(job.binding).profile
    longest = max(s.data['active_seconds'] for s in profile.stages
                  if s.stage_id in stages)
    c = job.controls
    # No new allocation after expiry; allow one already admitted stage and its
    # cleanup to finish. Parallel slots do not multiply that longest tail.
    extra=0
    if job.binding.task_id=='D6.5':
        from .d65_native_budget import extra_seconds
        extra=extra_seconds(job)
    return (approval['expires_at']-now + c.allocation_seconds+c.setup_seconds+longest
            +c.transfer_seconds+c.cleanup_seconds+120+extra)


def worker_affinity_observation(cpus):
    """Sample every live thread against a CPU ceiling, with bounded diagnostics.

    Narrowing is safe. Proc masks avoid TID syscalls across PID namespaces.
    This observes affinity, not a cgroup or protection against later escape.
    """
    allowed = set(cpus)
    result = dict(valid=False, expected=sorted(allowed)[:256], current=[],
                  outside_threads=[], checked_threads=0, exited_threads=0,
                  truncated=len(allowed)>256, reason='invalid_selected_cpus')
    if not allowed or any(type(cpu) is not int or cpu < 0 for cpu in allowed):
        return result
    try:
        current = set(os.sched_getaffinity(0))
        result['current'] = sorted(current)[:256]
        result['truncated'] |= len(current)>256
        valid = bool(current) and current <= allowed
        ceiling = sum(1 << cpu for cpu in allowed)
        for thread in Path('/proc/self/task').iterdir():
            try:
                status = (thread/'status').read_text()
            except (FileNotFoundError, ProcessLookupError):
                result['exited_threads'] += 1
                continue  # An exited thread has no remaining CPU access.
            masks = [line.partition(':')[2].strip() for line in status.splitlines()
                     if line.startswith('Cpus_allowed:')]
            if len(masks) != 1:
                result['reason'] = 'missing_thread_mask'
                return result
            mask = int(masks[0].replace(',', ''), 16)
            if not mask or mask & ~ceiling:
                valid = False
                observed = []
                bits = mask
                while bits and len(observed)<256:
                    low = bits & -bits
                    observed.append(low.bit_length()-1)
                    bits ^= low
                if len(result['outside_threads'])<8:
                    result['outside_threads'].append(dict(tid=int(thread.name),cpus=observed))
                else: result['truncated'] = True
                result['truncated'] |= bool(bits)
            result['checked_threads'] += 1
        result['valid'] = valid and result['checked_threads']>0
        result['reason'] = 'within_selected_ceiling' if result['valid'] else 'outside_or_empty_cpu_mask'
    except (OSError, ValueError):
        result['reason'] = 'thread_mask_unreadable'
    return result


def worker_affinity_within(cpus):
    return worker_affinity_observation(cpus)['valid']


def _restore_worker_affinity(root, own, cpus):
    """Allocation boundary repair after the exact worker proof has passed."""
    from .diagnostic_controller import _enforce_owned_affinity, _affinity_sample
    before = worker_affinity_observation(cpus)
    if before['valid']: return before
    observation = _affinity_sample()
    audit = dict(schema='harbor-worker-cpu-recovery-v1',expected=list(cpus),before=before,
                 repair=observation,recovered=False)
    try:
        _enforce_owned_affinity({os.getpid():own},cpus,observation=observation)
        after = worker_affinity_observation(cpus)
        audit.update(after=after,recovered=after['valid'])
    except Exception as exc:
        audit.update(error_type=type(exc).__name__,after=worker_affinity_observation(cpus))
    _write(Path(root)/('worker_cpu_recovery_'+str(time.time_ns())+'.json'),audit)
    _require_worker_checks('live',dict(cpu_affinity=audit['recovered']),cpu_affinity=audit['after'])
    return audit['after']


def verify_worker(root, proof, *, identity, job, approval, claim):
    """Existing artifact/development proof, with its original exact scope."""
    from .development_run import DevelopmentJob
    from .artifact_development_backend import ArtifactDevelopmentFactory, d43_case_profile
    if (type(job) is DevelopmentJob and type(job.backend_factory) is ArtifactDevelopmentFactory
            and d43_case_profile(job.profile)):
        from .d43_case_development_supervisor import verify_worker as d43_case_verify
        return d43_case_verify(root, proof, identity=identity, job=job, approval=approval, claim=claim)
    from .d54_development_backend import D54DevelopmentFactory
    if type(job) is DevelopmentJob and type(job.backend_factory) is D54DevelopmentFactory:
        from .d54_development_supervisor import verify_worker as d54_verify
        return d54_verify(root,proof,identity=identity,job=job,approval=approval,claim=claim)
    from .d43_development import D43DevelopmentFactory
    if type(job) is DevelopmentJob and type(job.backend_factory) is D43DevelopmentFactory:
        from .d43_development_supervisor import verify_worker as d43_verify
        return d43_verify(root,proof,identity=identity,job=job,approval=approval,claim=claim)
    from .d52_development import D52DevelopmentFactory
    if type(job) is DevelopmentJob and type(job.backend_factory) is D52DevelopmentFactory:
        from .d52_development_supervisor import verify_worker as d52_verify
        return d52_verify(root,proof,identity=identity,job=job,approval=approval,claim=claim)
    from .d55_development import D55DevelopmentFactory
    if type(job) is DevelopmentJob and type(job.backend_factory) is D55DevelopmentFactory:
        from .d55_development_supervisor import verify_worker as d55_verify
        return d55_verify(root,proof,identity=identity,job=job,approval=approval,claim=claim)
    spec = _read(_root(root)/SPEC_NAME)
    if spec.get('schema') == GENERIC_SCHEMA:
        from .controller_imports import verify
        verify(job, spec.get('controller_imports'), worker=True)
        schema = GENERIC_SCHEMA
    else:
        _dedicated_v1(job, spec)
        schema = 'harbor-artifact-supervisor-v1'
    return _verify_worker_scope(root,proof,identity=identity,approval=approval,claim=claim,
        limits=limits_for(job),case_stages=layout_for(job),
        schema=schema,spec_name=SPEC_NAME)


def _dedicated_v1(job, spec):
    """Existing D54/D55 owners call this verifier before their own scope proof.

    Other dedicated entrypoints call _verify_worker_scope with their own schema.
    A new generic worker cannot omit its import identity and use this route.
    """
    from .harbor_integration import ArtifactJob
    from .d54_native_backend import D54Factory
    from .d55_native_backend import D55Factory
    if type(job) is not ArtifactJob or spec.get('schema') != 'harbor-artifact-supervisor-v1':
        raise ContractError('Generic native supervisor requires versioned import identity')
    from .controller_imports import registered_factory
    factory = registered_factory(job).backend_factory
    prefix = 'd54' if type(factory) is D54Factory else 'd55' if type(factory) is D55Factory else None
    if (prefix is None or factory.recording_only
            or spec.get(prefix+'_owner_scope_sha256') is None
            or spec.get(prefix+'_wall_seconds') is None
            or spec.get(prefix+'_actual_audit_directories') is None
            or 'controller_imports' in spec):
        raise ContractError('Only the exact existing dedicated owner may use a v1 proof')


def _verify_worker_scope(root, proof, *, identity, approval, claim, limits, case_stages,
                         schema, spec_name):
    """Shared exact live process/rlimit proof; caller supplies a closed scope."""
    from .harbor_entry import verify_claim
    from .diagnostic_controller import _process_table
    root = _root(root)
    if not isinstance(proof, dict) or set(proof) != {'spec_sha256'}:
        raise ContractError('Cluster entry requires the Harbor resource supervisor')
    spec = _read(root/spec_name)
    if proof['spec_sha256'] != _sha(root/spec_name):
        raise ContractError('Supervisor launch specification changed')
    _require_worker_checks('scope',dict(schema=spec.get('schema')==schema,
        launch_identity=spec.get('identity')==identity,claim=spec.get('claim')==claim,
        approval_identity=spec.get('approval_sha256')==digest(approval),
        root=spec.get('root')==str(root),limits=spec.get('limits')==limits.to_dict(),
        case_stage_layout=spec.get('case_stages')==case_stages))
    verify_claim(claim, approval, identity, root)
    started, ready = _read(root/'controller_started.json'), _read(root/'controller_monitor_ready.json')
    worker = _read(root/'controller_worker.json')
    parent, pid = os.getppid(), os.getpid()
    table = _process_table()
    own = table.get(pid)
    parent_row = table.get(parent)
    _require_worker_checks('process_presence',dict(worker=own is not None,parent=parent_row is not None))
    _require_worker_checks('live',dict(started_parent_pid=started.get('pid')==parent,
        monitored_parent_pid=ready.get('pid')==parent,monitored_worker_pid=ready.get('worker_pid')==pid,
        monitored_worker_start=ready.get('worker_start')==own['start'],worker_ppid=own['ppid']==parent,
        worker_pgrp=own['pgrp']==pid,worker_session=own['session']==pid,
        started_workdir=started.get('workdir')==str(root),current_workdir=Path.cwd().resolve()==root,
        started_limits=started.get('limits')==limits.to_dict(),
        monitored_spec_sha=ready.get('worker_spec_sha256')==_sha(root/'controller_worker.json'),
        started_spec_sha=started.get('worker_spec_sha256')==ready['worker_spec_sha256'],
        argv_sha=started.get('argv_sha256')==hashlib.sha256(json.dumps(worker['argv'],separators=(',', ':')).encode()).hexdigest(),
        worker_argv=worker['argv']==spec['worker_argv'],
        cpu_count=len(worker['cpus'])==len(set(worker['cpus']))==limits.controller_cpu,
        address_space_rlimit=resource.getrlimit(resource.RLIMIT_AS)==(limits.controller_memory_mib*1024**2,)*2,
        file_size_rlimit=resource.getrlimit(resource.RLIMIT_FSIZE)==(limits.transfer_max_bytes,)*2))
    _restore_worker_affinity(root,own,worker['cpus'])
    return spec


def cleanup_resources(root, case_stages, *, seconds=300, api_factory=None, _audit_directories=None):
    """Pod cleanup delegates to the established exact namespace/owner/UID logic.

    Workload names come only from authenticated Pod/Workload audit metadata or
    positive live owned-resource responses. Unknown creation/workload identity remains unconfirmed.
    """
    from .d41_diagnostic import cleanup_owned_pods
    from caesrbench.runtime.kubernetes_qualification import Api
    root = _root(root)
    directories = audit_directories(root, case_stages) if _audit_directories is None else tuple(
        _root(path) for path in _audit_directories)
    if (not directories or len(set(directories))!=len(directories)
            or any(path==root or not path.is_relative_to(root) for path in directories)):
        raise ContractError('Independent recovery requires exact unique audit directories inside its run')
    observations, holder = {}, {}
    deadline = time.monotonic()+seconds
    class ObservedApi:
        def __init__(self):
            self.inner = (api_factory or Api)()
            self.namespace, self.pods = self.inner.namespace, self.inner.pods
            holder['api'] = self
        def call(self, route, method='GET', body=None):
            if time.monotonic() >= deadline: raise TimeoutError('Independent cleanup budget exhausted')
            result = self.inner.call(route, method, body)
            if method == 'GET' and route.startswith(self.pods+'/') and isinstance(result, dict):
                metadata = result.get('metadata', {})
                if metadata.get('uid'): observations[metadata['uid']] = metadata
            return result
    pod_result = cleanup_owned_pods(root, seconds=seconds, api_factory=ObservedApi,
                                   _audit_directories=directories)
    pod_rows = {Path(row['receipt']).parent:row for row in pod_result['pods']}
    workload_rows = []
    api = holder.get('api')
    for directory in directories:
        requested = directory/'requested.json'
        if not requested.exists(): continue
        row = dict(audit_directory=str(directory), cleanup_confirmed=False)
        workload_rows.append(row)
        try:
            if pod_rows.get(directory, {}).get('cleanup_confirmed') is not True:
                raise ContractError('Pod ownership cleanup must be confirmed before Workload reconciliation')
            request = _read(requested)['metadata']
            if 'kueue.x-k8s.io/queue-name' not in request.get('labels', {}):
                row.update(cleanup_confirmed=True, reason='no_kueue_queue_requested'); continue
            ownership = _read(directory/'ownership.json') if (directory/'ownership.json').exists() else None
            observed_uid = pod_rows[directory].get('uid')
            if ownership is None and observed_uid in observations:
                ownership = dict(namespace=api.namespace, name=request['name'], uid=observed_uid)
            if ownership is None:
                rejection = _read(directory/'creation-error.json') if (directory/'creation-error.json').exists() else {}
                if rejection.get('definitive_rejection'):
                    row.update(cleanup_confirmed=True, reason='creation_definitively_rejected'); continue
                raise ContractError('Unknown Pod creation identity cannot establish Workload absence')
            if (api is None or ownership.get('namespace') != api.namespace
                    or ownership.get('name') != request['name'] or not ownership.get('uid')):
                raise ContractError('Workload recovery Pod identity mismatch')
            uid = ownership['uid']
            names = set()
            recorded_workload_uid=None
            if (directory/'harbor-owned-workload.json').exists():
                from .artifact_backend import _owned_workload_identity
                name,recorded_workload_uid=_owned_workload_identity(
                    _read(directory/'harbor-owned-workload.json'),namespace=api.namespace,
                    pod_name=request['name'],pod_uid=uid)
                names.add(name)
            for file in ('created.json','allocated.json','running.json','harbor-owned-pod.json'):
                if not (directory/file).exists(): continue
                metadata = _read(directory/file).get('metadata', {})
                if (metadata.get('uid') != uid or metadata.get('name') != request['name']
                        or metadata.get('namespace') != api.namespace
                        or metadata.get('labels', {}).get('caesrbench-owner') != request['labels']['caesrbench-owner']):
                    raise ContractError('Pod audit ownership changed')
                for group in ('annotations','labels'):
                    value = metadata.get(group, {}).get('kueue.x-k8s.io/workload')
                    if value: names.add(value)
            if uid in observations:
                for group in ('annotations','labels'):
                    value = observations[uid].get(group, {}).get('kueue.x-k8s.io/workload')
                    if value: names.add(value)
            if not names:
                from urllib.parse import quote
                selector = quote('kueue.x-k8s.io/job-uid='+uid,safe='')
                base = '/apis/kueue.x-k8s.io/v1beta1/namespaces/'+api.namespace+'/workloads'
                matches = api.call(base+'?labelSelector='+selector)
                items = matches.get('items', []) if matches.get('api_error') is None else []
                # A positive exact owner match can recover a name lost before
                # audit publication. Empty selector output proves no creation
                # contract and must not be relabelled successful cleanup.
                if len(items) != 1: raise ContractError('Unknown Workload creation identity')
                metadata = items[0].get('metadata', {})
                if (metadata.get('labels', {}).get('kueue.x-k8s.io/job-uid') != uid
                        or metadata.get('namespace') != api.namespace
                        or not any(owner.get('uid') == uid and owner.get('kind') == 'Pod'
                            and owner.get('name') == request['name'] for owner in metadata.get('ownerReferences', []))):
                    raise ContractError('Workload selector did not establish Pod ownership')
                names.add(metadata.get('name'))
            if len(names) != 1: raise ContractError('Workload name missing or inconsistent')
            name = names.pop()
            relative_path(name)
            if '/' in name: raise ContractError('Invalid Workload name')
            route = '/apis/kueue.x-k8s.io/v1beta1/namespaces/'+api.namespace+'/workloads/'+name
            row.update(name=name, pod_uid=uid)
            if recorded_workload_uid is not None:row['workload_uid']=recorded_workload_uid
            workload = api.call(route)
            if workload.get('api_error') == 404:
                row.update(cleanup_confirmed=True, reason='observed_404'); continue
            metadata = workload.get('metadata', {})
            owners = metadata.get('ownerReferences', [])
            if (metadata.get('name') != name or metadata.get('namespace') != api.namespace
                    or not metadata.get('uid')
                    or (recorded_workload_uid is not None and metadata.get('uid')!=recorded_workload_uid)
                    or not any(owner.get('uid') == uid
                    and owner.get('kind') == 'Pod' and owner.get('name') == request['name'] for owner in owners)):
                raise ContractError('Workload ownership differs from exact Pod UID')
            deleted = api.call(route, 'DELETE', dict(apiVersion='v1',kind='DeleteOptions',
                preconditions=dict(uid=metadata['uid']), gracePeriodSeconds=0))
            if deleted.get('api_error') not in (None,404): raise ContractError('Workload deletion rejected')
            while time.monotonic() < deadline:
                if api.call(route).get('api_error') == 404:
                    row.update(cleanup_confirmed=True,reason='owned_uid_deleted_then_404'); break
                time.sleep(min(.25,max(0,deadline-time.monotonic())))
        except Exception as exc:
            row['error_type'] = type(exc).__name__
    result = dict(schema='harbor-artifact-independent-cleanup-v1',
        cleanup_confirmed=pod_result['cleanup_confirmed'] and all(row['cleanup_confirmed'] for row in workload_rows),
        pods=pod_result['pods'], workloads=workload_rows)
    # Original recovery_cleanup.json is retained separately as Pod-only evidence.
    _write(root/('harbor_recovery_'+str(time.time_ns())+'.json'), result)
    return result


def supervise(*, launch, approval_path, destination, api_factory=None):
    from .harbor_entry import load_job, check_approval, claim_approval
    from .diagnostic_controller import run_controller
    job, identity = load_job(**launch)
    from .development_run import DevelopmentJob
    from .d54_development_backend import D54DevelopmentFactory
    if type(job) is DevelopmentJob and type(job.backend_factory) is D54DevelopmentFactory:
        from .d54_development_supervisor import supervise as d54_supervise
        return d54_supervise(launch=launch,approval_path=approval_path,destination=destination,api_factory=api_factory)
    from .d43_development import D43DevelopmentFactory
    from .d43_native_job import D43NativeJob
    if type(job) is DevelopmentJob and type(job.backend_factory) is D43DevelopmentFactory:
        from .d43_development_supervisor import supervise as d43_supervise
        return d43_supervise(launch=launch,approval_path=approval_path,destination=destination,api_factory=api_factory)
    from .d52_development import D52DevelopmentFactory
    if type(job) is DevelopmentJob and type(job.backend_factory) is D52DevelopmentFactory:
        from .d52_development_supervisor import supervise as d52_supervise
        return d52_supervise(launch=launch,approval_path=approval_path,destination=destination,api_factory=api_factory)
    from .d55_development import D55DevelopmentFactory
    if type(job) is DevelopmentJob and type(job.backend_factory) is D55DevelopmentFactory:
        from .d55_development_supervisor import supervise as d55_supervise
        return d55_supervise(launch=launch,approval_path=approval_path,destination=destination,api_factory=api_factory)
    if type(job) is D43NativeJob:
        from .d43_job_supervisor import supervise as d43_supervise
        return d43_supervise(launch=launch,approval_path=approval_path,destination=destination,api_factory=api_factory)
    approval = _read(approval_path)
    check_approval(approval, identity)
    from . import controller_imports
    imports = controller_imports.identity(job)
    environment = controller_imports.environment(imports)
    root = _root(destination)
    if root.exists(): raise ContractError('Supervisor requires a new output directory')
    root.mkdir(parents=True, mode=0o700)
    claim = claim_approval(approval, identity, root)
    limits, layout = limits_for(job), layout_for(job)
    argv = [sys.executable, '-P', '-B', '-m', 'caesrbench.harbor.harbor_supervisor', '_worker', '--root', str(root)]
    spec = dict(schema=GENERIC_SCHEMA, root=str(root), launch=launch, controller_imports=imports,
        identity=identity, approval_path=str(Path(approval_path).absolute()), approval_sha256=digest(approval),
        claim=claim, limits=limits.to_dict(), case_stages=layout, worker_argv=argv)
    _write(root/SPEC_NAME, spec)
    previous = {sig:signal.getsignal(sig) for sig in (signal.SIGTERM,signal.SIGINT)}
    interrupted = False
    def terminate(_signal, _frame):
        nonlocal interrupted
        if not interrupted:
            interrupted = True
            raise KeyboardInterrupt('Supervisor cancellation requested')
    for sig in previous: signal.signal(sig, terminate)
    try:
        return run_controller(argv=argv, workdir=root, limits=limits,
            wall_seconds=wall_seconds(job, approval), environment=environment, cleanup_remote=lambda path:
                cleanup_resources(path, layout, seconds=limits.cleanup_seconds, api_factory=api_factory))
    finally:
        for sig, handler in previous.items(): signal.signal(sig, handler)


def recover_local_worker(root, *, seconds):
    """Recover an orphaned exact worker session; refuse a still-live supervisor.

    This is an explicit operator recovery action after parent loss, not a daemon
    that can survive its own SIGKILL. It reuses the controller's procfs identity
    checks and never signals the original parent or unrelated process groups.
    """
    from .diagnostic_controller import _process_table, _owned_processes, _signal_owned, KILL_WAIT_SECONDS
    root = _root(root)
    ready_path = root/'controller_monitor_ready.json'
    if not ready_path.exists():
        # No handshake does not prove that Popen never started a child. Only an
        # existing controller receipt may establish local cleanup in this case.
        receipt = _read(root/'controller_receipt.json') if (root/'controller_receipt.json').exists() else {}
        return dict(local_cleanup_confirmed=receipt.get('local_cleanup_confirmed') is True,
                    reason='no_worker_monitor_identity')
    ready = _read(ready_path)
    pid, start = ready['worker_pid'], ready['worker_start']
    table = _process_table()
    if pid in table and table[pid]['start'] != start:
        return dict(local_cleanup_confirmed=False, reason='worker_pid_reused')
    if (pid in table and table[pid]['state'] not in ('Z','X')
            and table[pid]['ppid'] == ready['pid'] and ready['pid'] in table):
        raise ContractError('Recovery refuses an actively supervised worker')
    identities = {pid:start}
    owned = _owned_processes(table,pid,identities)
    signals = []
    if owned:
        _signal_owned(owned,signal.SIGTERM); signals.append('SIGTERM')
        until = time.monotonic()+seconds
        while owned and time.monotonic() < until:
            time.sleep(min(.1,max(0,until-time.monotonic())))
            owned = _owned_processes(_process_table(),pid,identities)
        if owned:
            _signal_owned(owned,signal.SIGKILL); signals.append('SIGKILL')
            until = time.monotonic()+KILL_WAIT_SECONDS
            while owned and time.monotonic() < until:
                time.sleep(.1)
                owned = _owned_processes(_process_table(),pid,identities)
    return dict(local_cleanup_confirmed=not owned, signals=signals,
                scope='exact observed worker session/PID identities, not a containment boundary')


def worker(root):
    from .harbor_entry import load_job, run_trial
    root = _root(root)
    try:
        spec = _read(root/SPEC_NAME)
        job, identity = load_job(**spec['launch'])
        approval = _read(spec['approval_path'])
        if spec.get('schema') == GENERIC_SCHEMA:
            from .controller_imports import verify
            verify(job,spec.get('controller_imports'),worker=True,startup=True)
        proof = dict(spec_sha256=_sha(root/SPEC_NAME))
        verify_worker(root, proof, identity=identity, job=job, approval=approval, claim=spec['claim'])
        async def run():
            task = asyncio.current_task()
            asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)
            return await run_trial(launch=spec['launch'], approval=spec['approval_path'], destination=root,
                                   _supervision=proof, _claim=spec['claim'])
        asyncio.run(run())
        return 0
    except BaseException as exc:
        _write(root/'harbor_worker_failure.json', dict(**safe_worker_error(exc),
            status='cancelled' if isinstance(exc,asyncio.CancelledError) else 'infrastructure_error',
            primary_score=None, cleanup_required=True))
        return 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command',required=True)
    run = sub.add_parser('run')
    for name in ('provider','allow-provider','config','config-sha256'):
        run.add_argument('--'+name,required=True)
    run.add_argument('--approval'); run.add_argument('--destination')
    run.add_argument('--execute',action='store_true')
    w = sub.add_parser('_worker'); w.add_argument('--root',required=True)
    recovery = sub.add_parser('recover')
    recovery.add_argument('--root',required=True)
    recovery.add_argument('--spec-sha256',required=True)
    args = parser.parse_args(argv)
    if args.command == '_worker': return worker(args.root)
    if args.command == 'recover':
        root = _root(args.root)
        if _sha(root/SPEC_NAME) != args.spec_sha256: raise ContractError('Recovery specification changed')
        spec = _read(root/SPEC_NAME)
        from .harbor_entry import verify_claim
        approval = _read(spec['approval_path'])
        verify_claim(spec['claim'],approval,spec['identity'],root)
        local = recover_local_worker(root,seconds=spec['limits']['cleanup_seconds'])
        _write(root/('harbor_local_recovery_'+str(time.time_ns())+'.json'),local)
        if not local['local_cleanup_confirmed']:
            print(json.dumps(dict(local_cleanup_confirmed=False,remote_cleanup_confirmed=False)))
            return 1
        result = cleanup_resources(root,spec['case_stages'],seconds=spec['limits']['cleanup_seconds'])
        print(json.dumps(dict(cleanup_confirmed=result['cleanup_confirmed'])))
        return 0 if result['cleanup_confirmed'] else 1
    from .harbor_entry import load_job
    provider, separator, sha = args.allow_provider.partition('=')
    if not separator: parser.error('Expected allow-provider=SHA256')
    launch = dict(provider=args.provider,allow_provider={provider:sha},
        config=str(Path(args.config).absolute()),config_sha256=args.config_sha256)
    _, identity = load_job(**launch)
    if not args.execute:
        print(json.dumps(dict(verified=True,identity=identity,launch_sha256=digest(identity))))
        return 0
    if not args.approval or not args.destination: parser.error('Execute requires approval and destination')
    try:
        result = supervise(launch=launch,approval_path=args.approval,destination=args.destination)
    except KeyboardInterrupt:
        return 130
    print(json.dumps(dict(status=result['status'],local_cleanup_confirmed=result['local_cleanup_confirmed'],
        remote_cleanup_confirmed=result['remote_cleanup_confirmed'],primary_score=None)))
    return 0 if result['status']=='completed' and result['local_cleanup_confirmed'] and result['remote_cleanup_confirmed'] else 1


if __name__ == '__main__': raise SystemExit(main())
