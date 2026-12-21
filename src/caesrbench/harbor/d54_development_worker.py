"""Explicit D54 development learner payload with original combined regular log.

The legacy post worker stays unchanged. This source-derived payload retains its
fixed guest argv, original OCI limits and scientific code. It changes only the
trusted outer capture mode. Actual gVisor FD/limit classification is a separate
runtime gate; an outer SIGXFSZ is infrastructure failure, never a candidate zero.
"""
import hashlib
from pathlib import Path
import signal
from .schema import ContractError,digest

SCHEMA='harbor-d54-development-learner-process-v2'
LOG_BYTES=16*1024**2


def _replace(source,old,new):
    if source.count(old)!=1:raise ContractError('D54 development worker source preimage changed')
    return source.replace(old,new)


def worker_source():
    from . import d54_native_worker
    source=Path(d54_native_worker.__file__).read_text()
    source=_replace(source,"SCHEMA='harbor-d54-learner-process-v1'",'SCHEMA='+repr(SCHEMA))
    source=_replace(source,'from caesrbench.runtime.cpu_isolation import run_case',
        'from caesrbench.runtime.cpu_isolation import run_case,OwnedRegularLog')
    source=_replace(source,'request_sha=digest(value);cancel=threading.Event();reasons=[];result=None;deadline_observed=None',
        'request_sha=digest(value);cancel=threading.Event();reasons=[];result=None;deadline_observed=None;owned_log=None')
    source=_replace(source,"        result=run_case(Path(value['runsc']),control/'guest',mounts.rootfs,[],command_factory=fixed,",
        "        (control/'logs').mkdir(mode=0o700)\n        owned_log=OwnedRegularLog.create(control/'logs')\n"
        "        result=run_case(Path(value['runsc']),control/'guest',mounts.rootfs,[],command_factory=fixed,")
    source=_replace(source,"output_directory=control/'logs',cancel_event=cancel,observer=observe)",
        'regular_log=owned_log,cancel_event=cancel,observer=observe)')
    source=_replace(source,'        stopped_observed=time.monotonic()',
        "        stopped_observed=time.monotonic()\n        if result.get('exit_code')==-signal.SIGXFSZ:reasons.append('outer_regular_log_limit')")
    source=_replace(source,'    finally:\n        for sig,handler in previous.items():signal.signal(sig,handler)',
        '    finally:\n        if owned_log is not None and not owned_log._closed:owned_log.close()\n'
        '        for sig,handler in previous.items():signal.signal(sig,handler)')
    return source.replace('from .','from caesrbench.harbor.')


def daemon_program():
    from . import d54_native_daemon
    source=Path(d54_native_daemon.__file__).read_text()
    old='from . import d54_native_policy as policy,d54_native_worker as learner,d54_native_support as support'
    source=_replace(source,old,'from caesrbench.harbor import d54_native_policy as policy,d54_native_support as support')
    source=source.replace('from .','from caesrbench.harbor.')
    # Private module, no global sys.modules substitution of the historical worker.
    return ('import types\nlearner=types.ModuleType("_d54_development_owned_learner")\n'
        'exec('+repr(worker_source())+',learner.__dict__)\n'+source)


def control_program():
    from . import d54_native_control
    source=Path(d54_native_control.__file__).read_text()
    source=_replace(source,"        argv+=['--request',str(request),'--sha256',sha(payload)]",
        "        if role=='learner':argv=argv[:argv.index('-m')]+['-c',"+repr(daemon_program())+"]\n"
        "        argv+=['--request',str(request),'--sha256',sha(payload)]")
    return source+'''\nimport sys
raw=sys.stdin.buffer.read(LIMIT+1)
if len(raw)>LIMIT:raise ValueError('D54 development control metadata protection exceeded')
print(json.dumps(dispatch(sys.argv[1],sys.argv[2],sys.argv[3],json.loads(raw))))
'''


def verify_regular_log(request,result):
    if request.get('schema')!=SCHEMA or result.get('schema')!=SCHEMA or result.get('request_sha256')!=digest(request):
        raise ContractError('D54 regular log belongs to another explicit development worker')
    runsc=result.get('runsc',{});proof=runsc.get('regular_log',{});capture=proof.get('capture',{})
    if (runsc.get('cleanup_confirmed') is not True or runsc.get('process_identity_captured') is not True
            or runsc.get('surviving_host_processes')!=[] or runsc.get('cleanup_errors')!=[]
            or runsc.get('pipe_eof') is not False or type(runsc.get('exit_code')) is not int
            or runsc.get('launched') is not True or runsc.get('runtime_state_empty') is not True
            or runsc.get('exit_code')==-signal.SIGXFSZ
            or proof.get('schema')!='caesrbench-owned-regular-log-v1' or proof.get('parent_fd_closed') is not True
            or proof.get('owned_processes_stopped') is not True or proof.get('cleanup_confirmed') is not True
            or proof.get('captured_stdout_eof') is not False or proof.get('peer_cleanup_confirmed') is not False
            or capture.get('path')!=request['control_directory']+'/logs/learner.log'
            or capture.get('file_limit_bytes')!=LOG_BYTES or capture.get('parent_fd_closed') is not True
            or capture.get('stderr_to_stdout') is not True or capture.get('captured_stdout_eof') is not False
            or capture.get('limit_source')!='fixed trusted prlimit --fsize before authored runtime command'
            or type(capture.get('bytes')) is not int or not 0<=capture['bytes']<=LOG_BYTES
            or capture.get('owner_uid')!=1000 or capture.get('mode')!=0o600
            or type(capture.get('device')) is not int or type(capture.get('inode')) is not int):
        raise ContractError('D54 same-file original log or independently stopped capture is unconfirmed')
    from .schema import FileIdentity
    FileIdentity('learner.log',capture.get('sha256'))
    return capture


def identity():
    return dict(schema=SCHEMA,worker_source_sha256=hashlib.sha256(worker_source().encode()).hexdigest(),
        daemon_program_sha256=hashlib.sha256(daemon_program().encode()).hexdigest(),
        original_log_bytes=LOG_BYTES,original_feedback_tail_characters=16384,
        original_guest_argv_changed=False,outer_sigxfsz_is_candidate_failure=False,
        actual_gvisor_fd_and_signal_proven=False)
