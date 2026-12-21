"""Trusted D5.4 learner process owner, outside every learner-visible mount.

The worker runs only the original fixed runner through the pinned runsc. It
does not implement model tools, start support physics, accept submissions or
authorize Pods. A zero exit remains output_pending until the trusted original
prediction validator and independent support health/cleanup are confirmed.
"""
from .d5_time_policy import EXECUTION_SECONDS
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import signal
import stat
import threading
import time
import uuid

from .d54_native_policy import LearnerMounts,command,identity,verify_runtime
from .schema import ContractError,FileIdentity,canonical_bytes,digest

SCHEMA='harbor-d54-learner-process-v1'
CONTROL_BYTES=256*1024**2
CONTROL_RESERVE=4*1024**2


def publish(path,value):
    """Exclusive atomic trusted receipt; partial writes never become final."""
    path=Path(path);data=canonical_bytes(value)
    temporary=path.parent/('.publish-'+uuid.uuid4().hex)
    try:
        with temporary.open('xb') as stream:
            stream.write(data);stream.flush();os.fsync(stream.fileno())
        os.link(temporary,path)
    finally:temporary.unlink(missing_ok=True)


def read(path):
    path=Path(path);info=path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_size>4*1024**2
            or any(p.is_symlink() for p in (path,*path.parents))):
        raise ContractError('D5.4 trusted control message is linked, special or oversized')
    return json.loads(path.read_bytes())


def process_start(pid):
    return int(Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()[19])


def work_usage(root):
    """Same regular-file accounting as the original pilot, after and during run."""
    files=bytes_=maximum=0
    for path in Path(root).rglob('*'):
        try:info=path.lstat()
        except FileNotFoundError:continue
        if stat.S_ISREG(info.st_mode):
            files+=1;bytes_+=info.st_size;maximum=max(maximum,info.st_size)
    return dict(files=files,bytes=bytes_,largest_file_bytes=maximum,
        exceeded=files>128 or bytes_>64*1024**2 or maximum>16*1024**2)


def control_usage(root):
    size=0
    for path in (Path(root),*Path(root).rglob('*')):
        try:info=path.lstat()
        except FileNotFoundError:continue
        # runsc legitimately creates sockets under its private control tree.
        # No candidate-controlled path is traversed here.
        if stat.S_ISDIR(info.st_mode):size+=max(4096,info.st_blocks*512)
        elif stat.S_ISREG(info.st_mode):size+=max(info.st_size,info.st_blocks*512)
    return size


def check_request(value):
    required={'schema','request_id','lease_id','case_id','policy_sha256','seconds','expires_at_unix',
              'rootfs','public','submission','scratch','rpc_socket','runsc','control_directory','learner_files'}
    if (type(value) is not dict or set(value)!=required or value['schema']!=SCHEMA
            or type(value['request_id']) is not str or re.fullmatch('[0-9a-f]{32}',value['request_id']) is None
            or type(value['lease_id']) is not str or not value['lease_id']
            or type(value['case_id']) is not str or not value['case_id'].isidentifier()
            or value['policy_sha256']!=digest(identity())):
        raise ContractError('Exact D5.4 process scope/policy required')
    for key in ('seconds','expires_at_unix'):
        if type(value[key]) not in (int,float) or not math.isfinite(value[key]) or value[key]<=0:
            raise ContractError('Finite original D5.4 activity clock required')
    if value['seconds']>EXECUTION_SECONDS:raise ContractError('D5.4 learner wall allowance exceeds original1200seconds')
    for key in ('rootfs','public','submission','scratch','rpc_socket','runsc','control_directory'):
        path=Path(value[key])
        if not path.is_absolute() or path==Path('/') or path.resolve()!=path or any(p.is_symlink() for p in (path,*path.parents)):
            raise ContractError('D5.4 worker path must be canonical and unlinked')
    files=value['learner_files']
    if not isinstance(files,list) or not files or any(not isinstance(f,dict) or set(f)!={'path','sha256'} for f in files):
        raise ContractError('Exact D5.4 learner projection inventory required')
    for row in files:
        file=FileIdentity(**row)
        if not file.path.startswith(('public/','submission/')):raise ContractError('D5.4 learner inventory namespace differs')
    if len({f['path'] for f in files})!=len(files):raise ContractError('Duplicate D5.4 learner input')
    return value


def verify_inputs(value):
    files=value['learner_files']
    for namespace in ('public','submission'):
        root=Path(value[namespace]);wanted={f['path'].removeprefix(namespace+'/'):f['sha256'] for f in files if f['path'].startswith(namespace+'/')}
        actual=set()
        for path in root.rglob('*'):
            info=path.lstat()
            if stat.S_ISDIR(info.st_mode):continue
            if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_mode&0o222:
                raise ContractError('D5.4 immutable learner projection changed kind/alias/permissions')
            actual.add(path.relative_to(root).as_posix())
        if actual!=set(wanted):raise ContractError('D5.4 complete learner input inventory changed')
        for name,sha in wanted.items():FileIdentity(name,sha).verify(root)


def run_learner(value):
    from caesrbench.runtime.cpu_isolation import run_case
    value=check_request(value)
    if os.getuid()!=1000 or os.getgid()!=1000:raise ContractError('D5.4 native worker requires original nonroot1000 identity')
    control=Path(value['control_directory'])
    mounts=LearnerMounts(*(Path(value[k]) for k in ('rootfs','public','submission','scratch','rpc_socket')))
    for root in (mounts.rootfs,mounts.public,mounts.submission,mounts.scratch,mounts.rpc_socket.parent):
        if control.is_relative_to(root) or root.is_relative_to(control):raise ContractError('D5.4 control directory aliases learner data')
    control.mkdir(parents=False,exist_ok=False)
    start=time.monotonic();started_unix=time.time()
    deadline=min(start+value['seconds'],start+value['expires_at_unix']-started_unix)
    request_sha=digest(value);cancel=threading.Event();reasons=[];result=None;deadline_observed=None
    process=dict(pid=os.getpid(),start=process_start(os.getpid()))
    publish(control/'started.json',dict(schema=SCHEMA,request_sha256=request_sha,request_id=value['request_id'],
        lease_id=value['lease_id'],policy_sha256=value['policy_sha256'],worker_process=process,
        started_monotonic=start,started_unix=started_unix,activity_deadline_monotonic=deadline,state='validating'))
    previous={sig:signal.getsignal(sig) for sig in (signal.SIGINT,signal.SIGTERM)}
    def stop(*_):
        if 'controller_cancel' not in reasons:reasons.append('controller_cancel')
        cancel.set()
    def observe(_identities):
        nonlocal deadline_observed
        deadline_message=control/'deadline.json'
        if deadline_message.exists():
            expected=dict(schema=SCHEMA,request_id=value['request_id'],request_sha256=request_sha,
                expires_at_unix=value['expires_at_unix'],reason='original_activity_deadline')
            if read(deadline_message)!=expected:raise ContractError('D5.4 deadline stop request differs')
        if time.monotonic()>=deadline:
            if deadline_observed is None:deadline_observed=time.monotonic()
            if 'activity_deadline' not in reasons:reasons.append('activity_deadline')
            cancel.set()
        message=control/'cancel.json'
        if message.exists():
            row=read(message)
            if row!=dict(schema=SCHEMA,request_id=value['request_id'],request_sha256=request_sha,cancel=True):
                raise ContractError('D5.4 cancellation message differs from current process')
            stop()
        if work_usage(mounts.scratch)['exceeded']:
            if 'workspace_budget' not in reasons:reasons.append('workspace_budget')
            cancel.set()
        if control_usage(control)>CONTROL_BYTES-CONTROL_RESERVE:
            if 'controller_storage' not in reasons:reasons.append('controller_storage')
            cancel.set()
    for sig in previous:signal.signal(sig,stop)
    try:
        if value['expires_at_unix']<=time.time():raise TimeoutError('Original D5.4 clock expired before validation')
        verify_runtime(mounts.rootfs,'learner');verify_inputs(value);mounts.verify()
        remaining=min(deadline-time.monotonic(),value['expires_at_unix']-time.time())
        if remaining<=0:raise TimeoutError('Original D5.4 clock expired before learner startup')
        def fixed(runsc,bundle,rootfs,arguments):
            if arguments or rootfs!=mounts.rootfs:raise ContractError('D5.4 worker cannot run arbitrary guest arguments')
            return command(runsc,bundle,mounts,value['case_id'])
        result=run_case(Path(value['runsc']),control/'guest',mounts.rootfs,[],command_factory=fixed,
            wall_seconds=remaining,cpu_seconds=None,cpu_cores=1,max_output_bytes=65536,
            output_directory=control/'logs',cancel_event=cancel,observer=observe)
        stopped_observed=time.monotonic()
        usage=work_usage(mounts.scratch)
        if usage['exceeded'] and 'workspace_budget' not in reasons:reasons.append('workspace_budget')
        clean=result.get('cleanup_confirmed') is True
        status=('infrastructure_error' if not clean or any(r not in ('workspace_budget','activity_deadline') for r in reasons)
            else 'workspace_budget' if 'workspace_budget' in reasons
            else 'timeout' if result.get('status')=='timeout' or ('activity_deadline' in reasons and result.get('status')=='cancelled')
            else 'submission_error' if result.get('status')=='finished' and result.get('exit_code')!=0
            else 'output_pending' if result.get('status')=='finished' and result.get('exit_code')==0
            else 'infrastructure_error')
        final=dict(schema=SCHEMA,request_id=value['request_id'],request_sha256=request_sha,lease_id=value['lease_id'],
            worker_process=process,policy_sha256=value['policy_sha256'],status=status,cleanup_confirmed=clean,
            started_monotonic=start,started_unix=started_unix,finished_monotonic=time.monotonic(),work_usage=usage,
            clock_evidence_schema='harbor-d54-original-activity-clock-v1',activity_deadline_monotonic=deadline,
            activity_deadline_observed_monotonic=deadline_observed,process_stop_observed_monotonic=stopped_observed,
            control_allocated_bytes=control_usage(control),operational_failures=reasons,runsc=result,
            original_prediction_validated=False,support_health_confirmed=False,qualification_passed=False)
        publish(control/'finished.json',final);return final
    except BaseException as exc:
        publish(control/'failed.json',dict(schema=SCHEMA,request_id=value['request_id'],request_sha256=request_sha,
            worker_process=process,error_type=type(exc).__name__,cleanup_confirmed=False,
            status='infrastructure_error',independent_parent_cleanup_required=True))
        raise
    finally:
        for sig,handler in previous.items():signal.signal(sig,handler)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--request',type=Path,required=True);parser.add_argument('--request-sha256',required=True)
    args=parser.parse_args(argv)
    if hashlib.sha256(args.request.read_bytes()).hexdigest()!=args.request_sha256:
        raise ContractError('D5.4 trusted process request bytes changed')
    value=read(args.request);result=run_learner(value);print(json.dumps(result));return 0


if __name__=='__main__':raise SystemExit(main())
