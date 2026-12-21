"""Independent resource supervision for native C3 jobs in real Harbor Trials.

The default CLI operation verifies inputs only. Native resources require a
single-use external claim and the same live parent proof as artifact jobs.
"""
from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
import signal
import sys
import time

from .diagnostics import DiagnosticLimits
from .harbor_supervisor import (_read, _root, _sha, _write, _verify_worker_scope,
    cleanup_resources, recover_local_worker, safe_worker_error)
from .schema import ContractError, digest

SPEC_NAME = 'c3_job_supervisor.json'
SCHEMA = 'harbor-c3-job-supervisor-v1'


def scope_for(job, root):
    from .c3_job import C3Job
    from .c3_native_backend import NativeC3Admission, NativeC3BackendFactory
    from .scheduling import SchedulingScope
    if (type(job) is not C3Job or job.scope != 'cluster_diagnostic' or job.allow_models is not False
            or type(job.admission) is not NativeC3Admission
            or type(job.backend_factory) is not NativeC3BackendFactory):
        raise ContractError('Exact native C3 job/admission/factory required for supervision')
    identity = job.identity()
    if identity.get('production_transport') is not True:
        raise ContractError('Native transport identity required')
    root = _root(root)
    c = job.requests[0].controls
    if any(r.controls.to_dict() != c.to_dict() for r in job.requests):
        raise ContractError('One original controller envelope required')
    limits = DiagnosticLimits(pod_create_seconds=c.pod_create_seconds,queue_seconds=c.queue_seconds, setup_seconds=c.setup_seconds,
        transfer_seconds=c.transfer_seconds, cleanup_seconds=c.cleanup_seconds,
        summary_seconds=max(r.summary_seconds for r in job.requests), controller_cpu=c.controller_cpu,
        controller_memory_mib=c.controller_memory_mib, controller_storage_bytes=c.controller_storage_bytes,
        transfer_max_bytes=c.transfer.max_bytes, transfer_max_entries=c.transfer.max_entries,
        transfer_max_metadata_bytes=c.transfer.max_metadata_bytes)
    layout = [[r.case_id, role] for r in job.requests for role in r.stage_ids]
    scheduling = job.backend_factory.scheduling
    if (type(scheduling) is not SchedulingScope or scheduling.data['max_attempts'] != 1
            or scheduling.data['units'] != len(layout)
            or scheduling.data['max_pod_creations'] != len(layout)):
        raise ContractError('Native C3 Job requires exactly one Pod attempt per original role')
    run_root = root/'trials/c3/verifier/c3'
    directories = tuple(_root(p) for p in job.backend_factory.audit_directories(run_root))
    if (len(directories) != len(layout) or len(set(directories)) != len(layout)
            or any(p == run_root or not p.is_relative_to(run_root) for p in directories)):
        raise ContractError('Exact finite native C3 resource audit layout required')
    # This outer envelope is conservative. Mode clocks, shared queue allowance
    # and per-operation limits remain independent and can never be renewed.
    seconds = 120 + sum(r.active_seconds+r.summary_seconds+
        (c.queue_seconds if c.pod_create_seconds is None else len(r.stage_ids)*c.allocation_seconds)+
        c.setup_seconds+c.transfer_seconds+c.cleanup_seconds for r in job.requests)
    return limits, layout, directories, seconds


def verify_worker(root, proof, *, identity, job, approval, claim):
    limits, layout, directories, seconds = scope_for(job, root)
    spec = _verify_worker_scope(root, proof, identity=identity, approval=approval, claim=claim,
        limits=limits, case_stages=layout, schema=SCHEMA, spec_name=SPEC_NAME)
    if spec.get('audit_directories') != list(map(str, directories)) or spec.get('wall_seconds') != seconds:
        raise ContractError('Native C3 supervision layout or outer deadline changed')
    return spec


def _cleanup(root, spec, *, api_factory=None):
    return cleanup_resources(root, (), seconds=spec['limits']['cleanup_seconds'],
        api_factory=api_factory, _audit_directories=spec['audit_directories'])


def supervise(*, launch, approval_path, destination, api_factory=None):
    from .harbor_entry import load_job, check_approval, claim_approval
    from .diagnostic_controller import run_controller
    job, identity = load_job(**launch)
    if identity.get('schema') != 'harbor-c3-job-native-launch-v1':
        raise ContractError('Only the native C3 Job launch is supported')
    approval_path = _root(approval_path)
    approval = _read(approval_path)
    check_approval(approval, identity)
    root = _root(destination)
    limits, layout, directories, seconds = scope_for(job, root)
    if min(approval['expires_at'], job.admission.data['expires_at'])-time.time() < seconds:
        raise ContractError('Original native C3 windows must cover the complete fixed outer bound')
    if root.exists():
        raise ContractError('Native C3 supervisor needs a fresh result directory')
    root.mkdir(parents=True, mode=0o700)
    claim = claim_approval(approval, identity, root)
    argv = [sys.executable, '-B', '-m', 'caesrbench.harbor.c3_job_supervisor', '_worker', '--root', str(root)]
    spec = dict(schema=SCHEMA, root=str(root), launch=launch, identity=identity,
        approval_path=str(approval_path), approval_sha256=digest(approval), claim=claim,
        limits=limits.to_dict(), case_stages=layout, audit_directories=list(map(str, directories)),
        wall_seconds=seconds, worker_argv=argv)
    _write(root/SPEC_NAME, spec)
    previous = {sig:signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGINT)}
    interrupted = False
    def terminate(_signal, _frame):
        nonlocal interrupted
        if not interrupted:
            interrupted = True
            raise KeyboardInterrupt('Native C3 Job supervisor cancelled')
    for sig in previous: signal.signal(sig, terminate)
    try:
        receipt = run_controller(argv=argv, workdir=root, limits=limits, wall_seconds=seconds,
            cleanup_remote=lambda _: _cleanup(root, spec, api_factory=api_factory))
    finally:
        for sig, handler in previous.items(): signal.signal(sig, handler)
    from .d41 import _summary_protection
    with _summary_protection(limits.summary_seconds):
        clean = receipt.get('local_cleanup_confirmed') is True and receipt.get('remote_cleanup_confirmed') is True
        pending = None
        if clean and receipt.get('status') == 'completed':
            try:
                candidate = _read(root/'native_c3_job_pending.json')
                report = root/'trials/c3/verifier/c3/report.json'
                value = _read(report)
                if (candidate == dict(report_sha256=_sha(report), job_sha256=digest(identity['job']))
                        and value.get('job_sha256') == candidate['job_sha256']
                        and value.get('scope') == 'cluster_diagnostic'
                        and value.get('cleanup_confirmed') is True
                        and value.get('production_transport') is True
                        and value.get('primary_score') is None
                        and value.get('qualification_passed') is False):
                    pending = candidate
            except (OSError, ValueError, ContractError):
                pass
        final = dict(schema='harbor-c3-job-supervised-result-v1', launch_sha256=digest(identity),
            scope='cluster_diagnostic', primary_score=None, qualification_passed=False,
            allow_models=False, status='diagnostic_completed' if pending is not None else 'infrastructure_error',
            cleanup_confirmed=clean, local_cleanup_confirmed=receipt.get('local_cleanup_confirmed') is True,
            remote_cleanup_confirmed=receipt.get('remote_cleanup_confirmed') is True, report=pending)
        _write(root/'native_c3_job_result.json', final)
        return final


def worker(root):
    from .harbor_entry import load_job, run_trial
    root = _root(root)
    try:
        spec = _read(root/SPEC_NAME)
        job, identity = load_job(**spec['launch'])
        approval = _read(spec['approval_path'])
        proof = dict(spec_sha256=_sha(root/SPEC_NAME))
        verify_worker(root, proof, identity=identity, job=job, approval=approval, claim=spec['claim'])
        async def run():
            task = asyncio.current_task()
            asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)
            await run_trial(launch=spec['launch'], approval=spec['approval_path'], destination=root,
                _supervision=proof, _claim=spec['claim'])
        asyncio.run(run())
        report = root/'trials/c3/verifier/c3/report.json'
        _read(report)
        _write(root/'native_c3_job_pending.json', dict(report_sha256=_sha(report), job_sha256=digest(identity['job'])))
        return 0
    except BaseException as exc:
        _write(root/'native_c3_job_worker_failure.json', dict(**safe_worker_error(exc),
            status='cancelled' if isinstance(exc, asyncio.CancelledError) else 'infrastructure_error',
            primary_score=None, cleanup_required=True))
        return 1


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    run = sub.add_parser('run')
    for name in ('provider', 'allow-provider', 'config', 'config-sha256'):
        run.add_argument('--'+name, required=True)
    run.add_argument('--approval'); run.add_argument('--destination'); run.add_argument('--execute', action='store_true')
    child = sub.add_parser('_worker'); child.add_argument('--root', required=True)
    recover = sub.add_parser('recover'); recover.add_argument('--root', required=True); recover.add_argument('--spec-sha256', required=True)
    args = p.parse_args(argv)
    if args.command == '_worker': return worker(args.root)
    if args.command == 'recover':
        from .harbor_entry import verify_claim
        root = _root(args.root)
        if _sha(root/SPEC_NAME) != args.spec_sha256: raise ContractError('Native recovery specification changed')
        spec = _read(root/SPEC_NAME); approval = _read(spec['approval_path'])
        verify_claim(spec['claim'], approval, spec['identity'], root)
        local = recover_local_worker(root, seconds=spec['limits']['cleanup_seconds'])
        _write(root/('native_c3_job_local_recovery_'+str(time.time_ns())+'.json'), local)
        if not local['local_cleanup_confirmed']: return 1
        return 0 if _cleanup(root, spec)['cleanup_confirmed'] else 1
    from .harbor_entry import load_job
    provider, sep, sha = args.allow_provider.partition('=')
    if not sep: p.error('Expected allow-provider=SHA256')
    launch = dict(provider=args.provider, allow_provider={provider:sha},
        config=str(_root(args.config)), config_sha256=args.config_sha256)
    job, identity = load_job(**launch)
    if identity.get('schema') != 'harbor-c3-job-native-launch-v1': raise ContractError('Native C3 Job required')
    if not args.execute:
        import json
        print(json.dumps(dict(verified=True, identity=identity, launch_sha256=digest(identity))))
        return 0
    if not args.approval or not args.destination: p.error('Execute requires approval and destination')
    result = supervise(launch=launch, approval_path=args.approval, destination=args.destination)
    import json
    print(json.dumps(result))
    return 0 if result['status'] == 'diagnostic_completed' else 1


if __name__ == '__main__': raise SystemExit(main())
