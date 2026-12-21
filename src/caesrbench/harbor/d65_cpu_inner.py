"""Two supervised D65 CPU guests sharing one original activity/cgroup budget.

The trusted solver never mounts the accepted submission. Only anonymous pipes
join its material proxy to the isolated candidate guest; no host socket/network
or candidate pickle can reach the solver. This module allocates no Pods.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import subprocess
import stat
import time

ROLES = ('solver','material')


def extension_identity(*, revision=None):
    if revision not in (None,'harbor-d6-execution-20261109-v1'):raise ValueError('Unknown D65 resource revision')
    files={name:hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
           for name in ('d65_cpu_inner.py','d65_material_protocol.py','d65_material_guest.py','d65_timeout_worker.py')}
    result=dict(schema='harbor-d65-isolated-material-v3', files=files,
        original_adapter_sha256='e49f4b4383d6da55fc1c507dfc575db90d44f8f07e646e9a159cdd1f7f811af8',
        original_runner_sha256='b8a6e35bd9c815dee5d342d8939ad040b27120284bcc5f2d92c6d39994eac6e7',
        original_scorer_sha256='4b737595ce2281944b9f6054779e8edb4ca946a3611b997549b5f9f79eedcd0c',
        state_validation='original-initial-commit-restore-check-and-deepcopy-order',
        state_ownership='material-guest-capabilities-with-original-alias-and-checkpoint-lifetimes',
        material_state_bytes=8*1024**2,isolation='two-sibling-guests-one-original-pod-cgroup',
        original_cpu=16,original_memory_mib=16384,original_processes=128,
        original_scratch_bytes=8*1024**3,original_file_bytes=1024**3,
        original_entries=20000,new_cpu_memory_partition=False,
        timeout_completion=dict(schema='harbor-d65-issued-command-v1',process_stop_seconds=30,
            normal_late_completion=False,clock_domains_separate=True))
    if revision is not None:
        result.update(execution_resource_revision=revision,effective_limits=dict(
            aggregate_memory_mib=32768,workspace_mib=65536,runtime_mib=24576,cpu=16,
            process_descendants=128,scratch_file_bytes=1024**3,scratch_entries=20000,
            material_state_bytes=8*1024**2,scope='one-parent-stage-all-roles'))
    return result


def original_arguments(argv):
    if (type(argv) is not list or len(argv) != 11
            or argv[:5] != ['/usr/bin/env','PYTHONPATH=/public','python3','-m',
                            'caesrbench.tasks.d6_5_permanent.runner']
            or argv[5] != '--inputs' or argv[7:] != ['--material','/work/submission/material.py',
                                                   '--out','/work/output/result']
            or not argv[6].startswith('/public/cases/')
            or Path(argv[6]).parts[-1] != 'inputs.json'
            or len(Path(argv[6]).parts) != 5 or '..' in Path(argv[6]).parts):
        raise ValueError('Exact original D65 execution command required')
    return argv[6]


def process_ids(value):
    """Only the pinned runsc JSON process table, never guest self-reporting."""
    if type(value) is not list or not value:
        raise ValueError('Missing D65 guest process table')
    result = []
    # release-20260914.0 runsc/cmd/ps.go invokes control.PrintPIDsJSON,
    # which emits an integer array, not ProcessListToJSON's object rows.
    for row in value:
        if type(row) is not int or row <= 0:
            raise ValueError('Ambiguous D65 guest process identity')
        result.append(row)
    if len(result) != len(set(result)):
        raise ValueError('Duplicate D65 guest process identity')
    return result


def guest_count(context, directory):
    remaining=context.remaining()
    observation_seconds=min(2.,remaining)
    try:
        run = subprocess.run([str(context.runsc),'--root='+str(directory/'state'),
            'ps','--format=json','caesrbench-command'],capture_output=True,
            timeout=observation_seconds,env={'PATH':'/usr/bin:/bin','LANG':'C'},
            stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as exc:
        # Only an observation clipped by this original activity deadline may
        # enter the existing authenticated deadline/independent-cleanup path.
        # A full observer timeout, an early failure, or a legacy route stays
        # infrastructure failure; no command receives additional activity.
        if (context.config.get('schema')=='harbor-c2-cpu-stage-d6-20261109-v1'
                and remaining<2. and time.monotonic()>=context.effective_deadline):
            raise TimeoutError('Original D65 activity expired during process observation') from exc
        raise
    if run.returncode:
        raise RuntimeError('Owned D65 guest process enumeration unavailable')
    if len(run.stdout)>1024**2:
        raise ValueError('D65 guest process enumeration exceeds bounded envelope')
    return len(process_ids(json.loads(run.stdout)))


def role_spec(context, role, directory, inputs):
    from caesrbench.runtime.gpu_compatibility import oci_spec
    if (role not in ROLES or not {'/public','/work/submission','/opt/d65'} <= set(context.mounts)
            or not set(context.mounts) <= {'/public','/work/submission','/opt/d65','/package'}):
        raise ValueError('D65 isolated role requires the exact three projections')
    spec = oci_spec(context.rootfs,[],[],gpu_count=0)
    argv = ['/runtime/bin/python','-B','/opt/d65/d65_material_guest.py',role]
    if role == 'solver':
        argv += ['--inputs',inputs,'--out','/work/output/result']
    env = dict(context.config['guest']['environment'])
    spec['process'].update(args=argv,cwd='/work',user={'uid':1000,'gid':1000},
                          env=[k+'='+v for k,v in env.items()])
    spec['process']['rlimits']=[dict(type=k,soft=v,hard=v) for k,v in
        {'RLIMIT_NPROC':128,'RLIMIT_NOFILE':1024,'RLIMIT_CORE':0,'RLIMIT_FSIZE':1024**3}.items()]
    spec['linux']['namespaces'].append({'type':'user'})
    for key in ('uidMappings','gidMappings'):
        spec['linux'][key]=[dict(containerID=1000,hostID=1000,size=1)]
    spec['mounts']=[m for m in spec['mounts'] if m['destination']!='/tmp']
    def mount(target,source,readonly):
        spec['mounts'].append(dict(destination=target,type='bind',source=str(source),
            options=['rbind','ro' if readonly else 'rw','nosuid','nodev']))
    mount('/work',context.work/role,False)
    mount('/tmp',context.work/role/'tmp',False)
    mount('/public',context.mounts['/public'],True)
    mount('/opt/d65',context.mounts['/opt/d65'],True)
    if role == 'material':
        mount('/work/submission',context.mounts['/work/submission'],True)
    else:
        mount('/work/output',context.work/'output',False)
    return spec


def execute(request, context):
    try:
        return _execute(request, context)
    except Exception as exc:
        # Trusted metadata only: never persist exception text, argv or guest data.
        if 'd65_scope' in request:
            from .d65_timeout_worker import directory, publish
            frames=[];tb=exc.__traceback__
            while tb is not None and len(frames)<12:
                module=tb.tb_frame.f_globals.get('__name__','')
                if module in ('caesrbench.harbor.d65_cpu_inner','caesrbench.harbor.d65_timeout_worker','caesrbench.harbor.c2_cpu_worker'):
                    frames.append(dict(module=module,function=tb.tb_frame.f_code.co_name[:80],line=tb.tb_lineno))
                tb=tb.tb_next
            root=directory(request['command_id'],context.base)
            value=dict(schema='harbor-d65-startup-failure-v1',error_type=type(exc).__name__[:80],
                started_present=(root/'d65-started.json').exists(),frames=frames)
            try:publish(root/'d65-startup-failure.json',value)
            except Exception:pass
        raise


def _execute(request, context):
    from caesrbench.runtime.cpu_isolation import PipeEndpoints,run_case
    if (context.config['task_id']!='D6.5' or context.config['stage_id']!='execution'
            or context.probing or context.profile.gpu_count!=0
            or request['argv']!=context.config['argv']):
        raise ValueError('D65 dual guest executor is execution-only')
    inputs=original_arguments(request['argv'])
    if context.config['task_extension']!=extension_identity(revision=('harbor-d6-execution-20261109-v1' if context.config.get('schema')=='harbor-c2-cpu-stage-d6-20261109-v1' else None)):
        raise ValueError('D65 original ABI/material extension changed')
    helpers=Path(context.mounts['/opt/d65'])
    for name in ('d65_material_protocol.py','d65_material_guest.py'):
        if hashlib.sha256((helpers/name).read_bytes()).hexdigest()!=context.config['task_extension']['files'][name]:
            raise ValueError('D65 material helper bytes changed before launch')
    # The legacy no-scope worker path retains its existing refusal at expiry.
    # Only the task-owned native command controller issues this exact handshake.
    from .d65_timeout_worker import WorkerAudit
    audit=WorkerAudit(request,context) if 'd65_scope' in request else None
    for role in ROLES:
        work=context.work/role
        work.mkdir(exist_ok=False);work.chmod(0o777)
        (work/'tmp').mkdir();(work/'tmp').chmod(0o1777)
        context.register_role(role)
    output=context.work/'output'
    if context.config.get('schema')=='harbor-c2-cpu-stage-d6-20261109-v1':
        info=output.lstat()
        if not stat.S_ISDIR(info.st_mode) or any(output.iterdir()):
            raise ValueError('D65 requires the trusted empty published output directory')
    else:
        output.mkdir(exist_ok=False)
    output.chmod(0o777)
    # Each pipe end belongs to exactly one run_case. Parent copies are closed
    # after each Popen, so guest termination produces real peer EOF.
    a_read,a_write=os.pipe();b_read,b_write=os.pipe()
    endpoints={'solver':PipeEndpoints(b_read,a_write),'material':PipeEndpoints(a_read,b_write)}
    directories={role:context.base/(request['command_id']+'-'+role) for role in ROLES}
    results={};errors=[];peak_guest_processes=0;enumerated=set()
    def run(role):
        def observe(identities):
            if audit is not None:audit.observed(role,identities)
            context.observer(role,identities)
        def command(runsc,directory,rootfs,arguments):
            spec=role_spec(context,role,directory,inputs)
            (directory/'config.json').write_text(json.dumps(spec))
            return [str(runsc),'--ignore-cgroups','--root='+str(directory/'state'),
                '--shared-root='+str(directory/'shared'),'--host-settings=ignore',
                '--network=none','--host-uds=none','--platform=systrap','--overlay2=none',
                'run','--bundle='+str(directory),'caesrbench-command']
        result=run_case(context.runsc,directories[role],context.rootfs,[],
            command_factory=command,wall_seconds=context.remaining(),cpu_seconds=None,
            cpu_cores=context.profile.cpu_cores,pipe_endpoints=endpoints[role],
            cancel_event=context.cancel_event,observer=observe,
            output_directory=context.logs/role,max_output_bytes=1536*1024)
        context.complete_role(role,result)
        return result
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures={role:pool.submit(run,role) for role in ROLES}
        try:
            while not all(f.done() for f in futures.values()):
                context.remaining()
                if context.cancel_event.is_set():
                    if audit is not None:audit.cancellation()
                    break
                for role,future in futures.items():
                    if future.done() and role not in results:
                        results[role]=future.result()
                        # The service intentionally remains blocked for another
                        # request when the trusted solver completes. Its peer
                        # EOF closes it; a bounded cancellation also stops all
                        # runtime descendants without granting extra activity.
                        if role=='solver' or results[role]['status']!='finished':
                            context.cancel_event.set()
                if context.cancel_event.is_set():
                    if audit is not None:audit.cancellation()
                    break
                counts=[]
                for role in ROLES:
                    if futures[role].done():
                        continue
                    try:
                        counts.append(guest_count(context,directories[role]))
                        enumerated.add(role)
                    except RuntimeError:
                        if role in enumerated and not futures[role].done():
                            raise
                if len(counts)==2:
                    peak_guest_processes=max(peak_guest_processes,sum(counts))
                    context.ready_event.set()
                    if sum(counts)>128:
                        context.task_violation='process limit'
                        context.cancel_event.set()
                context.cancel_event.wait(.1)
        except Exception as exc:
            if audit is not None and isinstance(exc,TimeoutError) and time.monotonic()>=context.effective_deadline:
                audit.deadline();audit.cancellation()
            else:errors.append(type(exc).__name__+': '+str(exc))
            context.cancel_event.set()
        finally:
            context.cancel_event.set()
            for role,future in futures.items():
                try:
                    results[role]=future.result(timeout=7)
                except Exception as exc:
                    errors.append(role+': '+type(exc).__name__)
                try:
                    endpoints[role].close()
                except Exception as exc:
                    errors.append(role+' endpoint close: '+type(exc).__name__)
    clean=(set(results)==set(ROLES) and all(r.get('cleanup_confirmed') is True and
        r.get('protocol',{}).get('protocol_cleanup_confirmed') is True for r in results.values()))
    solver=results.get('solver',{})
    if enumerated!=set(ROLES):
        errors.append('Both isolated guest process tables were not independently observed')
    if (audit is not None and audit.cause is None and time.monotonic()>=context.effective_deadline
            and any(r.get('status')=='timeout' for r in results.values())):
        audit.deadline();audit.cancellation()
    timed_out=audit is not None and audit.cause is not None and not errors and clean
    completed=not errors and clean and solver.get('status')=='finished'
    return dict(status='timeout' if timed_out else 'finished' if completed else 'infrastructure_error',
        exit_code=124 if timed_out else solver.get('exit_code') if not errors else None,cleanup_confirmed=clean,
        stdout=solver.get('stdout',''),stderr=solver.get('stderr',''),roles=results,
        protocol=dict(both_guest_cleanups_confirmed=clean,anonymous_pipes=True,
            candidate_mounted_in_solver=False,shared_memory=False,host_uds=False,
            peak_guest_processes=peak_guest_processes,guest_process_limit=128,
            original_activity_deadline=context.effective_deadline,deadline_reset=False),
        errors=errors,**({'d65_completion':audit.receipt(results,clean,errors)} if audit is not None else {}))
