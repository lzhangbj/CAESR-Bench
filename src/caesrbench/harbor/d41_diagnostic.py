"""Opt-in finite D4.1 engineering diagnostic CLI; default operations create no Pods.

The approval document is a reviewed maintainer input, not a signature service or
proof of user consent. This CLI never manufactures a positive approval document.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
from importlib import metadata
import json
import math
import os
from pathlib import Path
import resource
import signal
import sys
import time
import uuid

from .d41 import evaluate_d41
from .d41_driver import develop_sample, static_submission
from .d41_package import PreparedD41, TASK, RUNTIME, _sha
from .diagnostics import DiagnosticAuthority, DiagnosticPlan, make_d41_plan
from .lifecycle import AcceptedArtifact
from .pipeline import ReleasedDevelopment
from .registry import load_profiles
from .schema import ContractError, TaskBinding, canonical_bytes, digest

LAUNCH_SCHEMA = 'harbor-d41-launch-v1'


def read(path):
    return json.loads(Path(path).read_text())


def write(path, value):
    path = Path(path)
    temporary = path.with_name('.'+path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        with temporary.open('x') as stream:
            os.chmod(temporary, 0o600)
            stream.write(canonical_bytes(value).decode()+'\n')
        os.link(temporary, path)  # Atomic publication, refusing an existing receipt.
    finally:
        temporary.unlink(missing_ok=True)


def trusted_path(path):
    path = Path(path).absolute()
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ContractError('Diagnostic input/output has linked ancestors')
    return path.resolve(strict=True)


def load_inputs(source_root, public_root, package_root):
    source, public, package = map(trusted_path, (source_root, public_root, package_root))
    path = public.parent/'execution_contract.json'
    prepared = PreparedD41(source, source/TASK, source/RUNTIME, public, path,
                           canonical_bytes(read(path)).decode(), _sha(path))
    binding = TaskBinding.from_dict(read(package/'binding.json'))
    profile = load_profiles(revision='round2')['D4.1']
    return dict(prepared=prepared, binding=binding, profile=profile, package_root=package)


def installation_identity():
    """Bind the installed controller tree and dependency RECORD member bytes.

    The frozen guest runtime is checked separately, file by file. These controller
    dependencies are explicitly observed, not relabelled as a qualified runtime.
    """
    import importlib
    import caesrbench
    root = trusted_path(Path(caesrbench.__file__).parent)
    files = {str(p.relative_to(root)): _sha(trusted_path(p)) for p in sorted(root.rglob('*'))
             if p.is_file() and p.suffix not in ('.pyc', '.pyo') and '__pycache__' not in p.parts}
    dependencies = {}
    for name, module_name in [('numpy','numpy'),('scipy','scipy'),('trimesh','trimesh'),
                              ('libigl','igl'),('Pillow','PIL'),('threadpoolctl','threadpoolctl')]:
        dist = metadata.distribution(name)
        module = importlib.import_module(module_name)
        origin = trusted_path(module.__file__)
        record = dist.read_text('RECORD')
        if record is None or not dist.files:
            raise ContractError('Controller dependency requires installed RECORD: '+name)
        members = {}
        for member in dist.files:
            if member.suffix in ('.pyc', '.pyo') or '__pycache__' in member.parts:
                continue
            target = trusted_path(dist.locate_file(member))
            members[str(member)] = dict(path=str(target), sha256=_sha(target))
        dependencies[name] = dict(version=dist.version, module=str(origin), module_sha256=_sha(origin),
                                 record_sha256=hashlib.sha256(record.encode()).hexdigest(), files=members)
    for name, version in [('libigl','2.6.3'), ('trimesh','5.1.0')]:
        if dependencies[name]['version'] != version:
            raise ContractError('Incorrect pinned controller dependency: '+name)
    return dict(root=str(root), files=files, python=sys.version, executable=sys.executable,
                executable_sha256=_sha(Path(sys.executable)), dependencies=dependencies,
                dependency_scope='all installed RECORD members except bytecode; not qualification')


def sample_identity(sample, manifest, source_commit):
    import re
    sample, manifest = trusted_path(sample), trusted_path(manifest)
    if not re.fullmatch('[0-9a-f]{40}', source_commit):
        raise ContractError('Fixed sample requires its full source commit')
    data = read(manifest)
    if data.get('schema') != 'd41-diagnostic-samples-v1' or data.get('task_id') != 'D4.1':
        raise ContractError('Unrecognized D4 fixed-sample manifest')
    identity = static_submission(sample)
    files = {f.path:f.sha256 for f in identity.files}
    matches = [name for name, row in data['samples'].items()
               if row.get('files') == files and row.get('static_valid') is True]
    if len(matches) != 1:
        raise ContractError('Sample does not match one statically legal D4 fixed sample')
    return dict(root=str(sample), manifest=str(manifest), manifest_sha256=_sha(manifest),
                source_commit=source_commit, sample_id=matches[0], files=files)


def reused_acceptance(path, inputs, sample):
    path = trusted_path(path)
    release = read(path)
    accepted = AcceptedArtifact(trusted_path(release['accepted_root']), release['accepted_receipt_sha256'])
    released = ReleasedDevelopment(release['binding_sha256'], release['accepted_receipt_sha256'], release['cleanup'])
    released.verify(inputs['binding'], accepted)
    data = accepted.verify()
    if (data['profile_sha256'] != inputs['profile'].sha256
            or {f['path']:f['sha256'] for f in data['files']} != sample['files']):
        raise ContractError('Reused acceptance differs from approved fixed sample/profile')
    return accepted, released


def build_launch(args):
    inputs = load_inputs(args.source_root, args.public_root, args.package_root)
    plan = make_d41_plan(**inputs, mode=args.mode, case_id=args.case_id)
    sample = sample_identity(args.sample, args.sample_manifest, args.sample_source_commit)
    reused = None
    if args.development_release:
        reused_acceptance(args.development_release, inputs, sample)
        reused = dict(path=str(trusted_path(args.development_release)), sha256=_sha(Path(args.development_release)))
    elif args.mode != 'single_case':
        raise ContractError('Expanded coverage must reuse the original accepted development release')
    return dict(schema_version=LAUNCH_SCHEMA, diagnostic_plan=plan.data,
                diagnostic_plan_sha256=plan.sha256, sample=sample,
                installation=installation_identity(), development_release=reused,
                primary_score_allowed=False, pods_authorized=False)


def verify_launch(value):
    if value.get('schema_version') != LAUNCH_SCHEMA or value.get('primary_score_allowed') is not False:
        raise ContractError('Malformed diagnostic launch document')
    plan = DiagnosticPlan.from_dict(value['diagnostic_plan'])
    if value['diagnostic_plan_sha256'] != plan.sha256:
        raise ContractError('Diagnostic plan digest mismatch')
    roots = plan.data['roots']
    inputs = load_inputs(roots['source_root'], roots['public_root'], roots['package_root'])
    plan.verify_inputs(**inputs)
    sample = value['sample']
    if sample_identity(sample['root'], sample['manifest'], sample['source_commit']) != sample:
        raise ContractError('Fixed sample identity changed')
    if installation_identity() != value['installation']:
        raise ContractError('Installed controller/dependencies changed since planning')
    if value['development_release']:
        released = value['development_release']
        if _sha(trusted_path(released['path'])) != released['sha256']:
            raise ContractError('Development release changed')
        reused_acceptance(released['path'], inputs, sample)
    elif plan.data['mode'] != 'single_case':
        raise ContractError('Expanded coverage requires the same accepted artifact')
    return plan, inputs


def check_approval(approval, launch, *, now=None):
    now = time.time() if now is None else now
    plan = DiagnosticPlan.from_dict(launch['diagnostic_plan'])
    if (approval.get('allow_pods') is not True or approval.get('allow_models') is not False
            or approval.get('launch_sha256') != digest(launch)
            or approval.get('mode') != plan.data['mode']
            or approval.get('case_ids') != list(plan.selected_case_ids)
            or not isinstance(approval.get('authorization_ref'), str)
            or not approval['authorization_ref'].strip()):
        raise ContractError('Explicit reviewed approval for this exact diagnostic is required')
    start, end = approval.get('not_before'), approval.get('expires_at')
    if (type(start) not in (int,float) or type(end) not in (int,float)
            or not math.isfinite(start) or not math.isfinite(end)
            or not start <= now < end or not 0 < end-start <= 86400):
        raise ContractError('Diagnostic approval expired or has an invalid finite window')
    return end


def approval_claim_path(approval, launch):
    package = trusted_path(launch['diagnostic_plan']['roots']['package_root'])
    ledger = package.parent/'.harbor-diagnostic-approvals'
    if ledger.is_symlink():
        raise ContractError('Linked diagnostic approval ledger')
    ledger.mkdir(mode=0o700, exist_ok=True)
    return ledger/(digest(approval)+'.json')


def claim_approval(path, approval, launch, output):
    """Durable one-shot claim; retry requires another explicitly reviewed approval."""
    path = trusted_path(path)
    claim = approval_claim_path(approval, launch)
    value = dict(approval_sha256=digest(approval), launch_sha256=digest(launch),
                 output=str(output), claimed_at=time.time(), approval_path=str(path))
    try:
        write(claim, value)
    except FileExistsError as exc:
        raise ContractError('This approval was already claimed; no implicit diagnostic retry') from exc
    write(output/'approval_claim.json', dict(path=str(claim), sha256=_sha(claim)))


def controller_wall_seconds(plan, approval_expiry, *, now=None):
    """Expiry forbids new allocations; one already-started stage may finish.

    Reserve its complete queue/setup/activity/transfer/cleanup envelope, plus
    summary. This does not reset any stage deadline or allow post-expiry launches.
    """
    now = time.time() if now is None else now
    if approval_expiry <= now:
        raise ContractError('Diagnostic approval expired before controller start')
    limits = plan.limits
    longest_activity = max(stage['active_seconds'] for stage in plan.data['activity'].values())
    tail = (limits.queue_seconds + limits.setup_seconds + longest_activity
            + limits.transfer_seconds + limits.cleanup_seconds + limits.summary_seconds)
    return approval_expiry-now+tail


def cleanup_owned_pods(workdir, *, api_factory=None, seconds=300, case_ids=(), _audit_directories=None):
    """Reconcile only exact owned names, labels and UIDs, never a namespace sweep."""
    from caesrbench.runtime.kubernetes_qualification import Api
    from .schema import relative_path
    workdir = trusted_path(workdir)
    if _audit_directories is None:
        directories = [workdir/'development_backend/backend']
        for case in case_ids:
            relative_path(case)
            if '/' in case: raise ContractError('Recovery case must be a single component')
            directories.extend(workdir/'evaluation'/case/(stage+'_backend')/'backend'
                               for stage in ('execution','judge'))
    else:
        # Trusted newer controllers supply an exact finite layout, never a glob
        # or a search through candidate payloads. Keep the original D4.1 default.
        directories = tuple(Path(path).absolute() for path in _audit_directories)
        if len(set(directories)) != len(directories) or any(
                not path.is_relative_to(workdir) or '..' in path.parts
                or any(p.is_symlink() for p in (path, *path.parents)) for path in directories):
            raise ContractError('Recovery audit directories must be distinct and within the run')
    requests = [directory/'requested.json' for directory in directories
                if (directory/'requested.json').exists()]
    # Only controller-owned audit paths; never discover receipts inside artifacts.
    for path in requests: trusted_path(path)
    ledger = dict(schema_version='harbor-owned-pod-recovery-v1',
                  requested_receipts=[str(path) for path in requests])
    (workdir/'owned_pods.json').write_bytes(canonical_bytes(ledger))
    if not requests:
        return dict(cleanup_confirmed=True, pods=[])
    api = (api_factory or Api)()
    end, rows = time.monotonic()+seconds, []
    for path in requests:
        row = dict(receipt=str(path), cleanup_confirmed=False)
        rows.append(row)
        try:
            if time.monotonic() >= end: raise TimeoutError('Recovery cleanup budget exhausted')
            meta = read(path)['metadata']
            name, owner = meta['name'], meta['labels']['caesrbench-owner']
            if meta['namespace'] != api.namespace or not name.startswith('caesrbench-session-') or '/' in name:
                raise ContractError('Recovery Pod identity differs from trusted namespace')
            ownership = read(path.parent/'ownership.json') if (path.parent/'ownership.json').exists() else None
            route = api.pods+'/'+name
            pod = api.call(route)
            if pod.get('api_error') == 404:
                # Unknown creation can still commit after a transport timeout.
                rejection = read(path.parent/'creation-error.json') if (path.parent/'creation-error.json').exists() else {}
                row['cleanup_confirmed'] = bool(ownership or rejection.get('definitive_rejection'))
                row['reason'] = 'absent_known_uid' if ownership else 'creation_outcome_unknown'
                continue
            actual = pod.get('metadata', {})
            if (actual.get('name') != name or actual.get('namespace') != api.namespace
                    or actual.get('labels', {}).get('caesrbench-owner') != owner or not actual.get('uid')
                    or (ownership and ownership['uid'] != actual['uid'])):
                raise ContractError('Recovery refuses an unowned or replaced Pod')
            row.update(name=name, uid=actual['uid'])
            if time.monotonic() >= end: raise TimeoutError('Recovery cleanup budget exhausted')
            result = api.call(route, 'DELETE', dict(apiVersion='v1', kind='DeleteOptions',
                preconditions=dict(uid=actual['uid']), gracePeriodSeconds=3))
            if result.get('api_error') not in (None,404):
                raise ContractError('Recovery deletion rejected')
            while time.monotonic() < end:
                if api.call(route).get('api_error') == 404:
                    row['cleanup_confirmed'] = True
                    break
                time.sleep(1)
        except Exception as exc:
            row['error_type'] = type(exc).__name__
    result = dict(cleanup_confirmed=all(r['cleanup_confirmed'] for r in rows), pods=rows)
    (Path(workdir)/'recovery_cleanup.json').write_bytes(canonical_bytes(result))
    return result


async def execute_launch(launch, approval, output):
    plan, inputs = verify_launch(launch)
    expiry = check_approval(approval, launch)
    authority = DiagnosticAuthority()
    permit = authority.issue(plan, ttl_seconds=max(1, int(expiry-time.time())),
        launch_authorized=True, authorization_ref=approval['authorization_ref'])
    authority.claim_launch(permit, plan)
    def launch_check():
        check_approval(approval, launch)
        authority.verify(permit, plan, for_launch=True)
    write(output/'permit.json', permit.to_dict())
    if launch['development_release']:
        accepted, released = reused_acceptance(launch['development_release']['path'], inputs, launch['sample'])
    else:
        accepted, released = await develop_sample(**{k:v for k,v in inputs.items() if k != 'package_root'},
            plan=plan, sample=Path(launch['sample']['root']), output=output, launch_check=launch_check,
            expected_files=launch['sample']['files'])
    return await evaluate_d41(**inputs, accepted=accepted, development=released,
        controls=plan.limits.control_limits(), output=output/'evaluation',
        diagnostic_plan=plan, launch_check=launch_check)


def worker(plan_path, approval_path, output):
    launch, approval = read(plan_path), read(approval_path)
    plan = DiagnosticPlan.from_dict(launch['diagnostic_plan'])
    start = read(output/'controller_started.json')
    claim = read(output/'approval_claim.json')
    claimed_path = trusted_path(claim['path'])
    claimed = read(claimed_path)
    if (claimed_path != approval_claim_path(approval, launch)
            or claim['sha256'] != _sha(claimed_path) or claimed['output'] != str(output)
            or claimed['launch_sha256'] != digest(launch) or claimed['approval_sha256'] != digest(approval)):
        raise ContractError('Worker has no matching durable approval claim')
    if (start['pid'] != os.getppid() or start['limits'] != plan.limits.to_dict()
            or len(os.sched_getaffinity(0)) > plan.limits.controller_cpu
            or resource.getrlimit(resource.RLIMIT_AS)[0] not in range(1, plan.limits.controller_memory_mib*1024**2+1)
            or resource.getrlimit(resource.RLIMIT_FSIZE)[0] not in range(1, plan.limits.transfer_max_bytes+1)):
        raise ContractError('Diagnostic worker must run under the resource supervisor')
    async def run():
        task = asyncio.current_task()
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)
        return await execute_launch(launch, approval, output)
    try:
        report = asyncio.run(run())
        return 0 if report.get('status') not in ('infrastructure_error', 'incomplete') else 1
    except BaseException as exc:
        write(output/'worker_failure.json', dict(error_type=type(exc).__name__,
            primary_score=None, status='infrastructure_error', cleanup_required=True))
        return 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('plan', help='Validate inputs and write plan only; no cluster API')
    for flag in ('source-root','public-root','package-root','sample','sample-manifest','sample-source-commit','output'):
        p.add_argument('--'+flag, required=True)
    p.add_argument('--mode', choices=('single_case','all_serial','all_two_slots'), default='single_case')
    p.add_argument('--case-id')
    p.add_argument('--development-release')
    for command in ('run', '_worker'):
        p = sub.add_parser(command)
        p.add_argument('--plan', required=True)
        p.add_argument('--approval', required=command == '_worker')
        p.add_argument('--output', required=True)
        if command == 'run': p.add_argument('--execute', action='store_true')
    args = parser.parse_args(argv)
    output = Path(args.output).absolute()
    if any(p.is_symlink() for p in (output, *output.parents)):
        raise ContractError('Diagnostic output has linked ancestors')
    if args.command == '_worker':
        return worker(args.plan, args.approval, output)
    if args.command == 'plan':
        launch = build_launch(args)
        output.mkdir(parents=True, exist_ok=False)
        write(output/'launch.json', launch)
        plan = DiagnosticPlan.from_dict(launch['diagnostic_plan'])
        write(output/'approval.template.json', dict(allow_pods=False, allow_models=False,
            launch_sha256=digest(launch), mode=plan.data['mode'], case_ids=list(plan.selected_case_ids),
            authorization_ref='', not_before=None, expires_at=None))
        print(canonical_bytes(dict(status='plan_only', launch_sha256=digest(launch), output=str(output))).decode())
        return 0
    launch = read(trusted_path(args.plan))
    if not args.execute:
        plan, _ = verify_launch(launch)
        print(canonical_bytes(dict(status='verified_plan_only', diagnostic_plan_sha256=plan.sha256,
                                  pods_created=0, model_calls=0)).decode())
        return 0
    if not args.approval:
        raise ContractError('--execute requires the reviewed approval document')
    approval_path = trusted_path(args.approval)
    approval = read(approval_path)
    expiry = check_approval(approval, launch)  # Before a process or API is started.
    plan, _ = verify_launch(launch)
    output.mkdir(parents=True, exist_ok=False)
    write(output/'launch.json', launch)
    write(output/'approval.json', approval)
    claim_approval(approval_path, approval, launch, output)
    from .diagnostic_controller import run_controller
    result = run_controller(argv=[sys.executable, '-m', 'caesrbench.harbor.d41_diagnostic', '_worker',
        '--plan', str(output/'launch.json'), '--approval', str(output/'approval.json'), '--output', str(output)],
        workdir=output, limits=plan.limits,
        wall_seconds=controller_wall_seconds(plan, expiry),
        cleanup_remote=lambda root: cleanup_owned_pods(root, seconds=plan.limits.cleanup_seconds,
                                                       case_ids=plan.selected_case_ids))
    print(canonical_bytes(result).decode())
    return 0 if (result.get('status') == 'completed' and result.get('remote_cleanup_confirmed') is True
                 and result.get('local_cleanup_confirmed') is True) else 1


if __name__ == '__main__':
    raise SystemExit(main())
