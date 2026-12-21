"""Trusted support-side scorer child ownership; no resource allocation gate.

The original session deadline stops scientific activity. TERM3s/KILL10s is
bounded process recovery only; cleanup does not authorize feedback or renew the
session. The outer owner still must release the Pod and stop other role writers.
"""
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import time
from . import d54_development_scoring_worker as worker,d54_native_control as control
from .schema import ContractError,canonical_bytes,digest
from caesrbench.runtime.cpu_isolation import process_table,track_descendants,surviving_processes,kill_owned

LOG_BYTES=32*1024**2


def own_child(argv,env,directory,*,deadline,cancelled):
    """Own one fixed trusted child; callable only by the task's sealed launcher."""
    process=None;identities={};reason='infrastructure_error';errors=[];started=time.monotonic();returncode=None
    try:
        if cancelled() or time.monotonic()>=deadline:raise TimeoutError('D54 scorer session already closed')
        with (directory/'scorer.log').open('xb') as log:
            process=subprocess.Popen(argv,env=env,cwd=directory,stdin=subprocess.DEVNULL,
                stdout=log,stderr=subprocess.STDOUT,start_new_session=True,close_fds=True)
        row=process_table().get(process.pid)
        if row is None:raise ContractError('D54 scorer child identity unavailable')
        identities[process.pid]=row[1]
        control.publish(directory/'child.json',dict(pid=process.pid,start=row[1],session_deadline_monotonic=deadline))
        while True:
            track_descendants(process_table(),identities)
            if cancelled():reason='controller_cancel';break
            if time.monotonic()>=deadline:reason='original_session_deadline';break
            if (directory/'scorer.log').stat().st_size>LOG_BYTES:reason='operational_log_limit';break
            if process.poll() is not None:
                reason='completed' if process.returncode==0 else 'worker_failed';break
            time.sleep(min(.05,max(.001,deadline-time.monotonic())))
    except BaseException as exc:errors.append(type(exc).__name__+':'+str(exc))
    finally:
        cleanup_started=time.monotonic();cleanup_end=cleanup_started+13
        if process is not None:
            try:
                track_descendants(process_table(),identities)
                if process.poll() is None:
                    process.terminate()
                    try:process.wait(timeout=min(3,max(.001,cleanup_end-time.monotonic())))
                    except subprocess.TimeoutExpired:pass
                track_descendants(process_table(),identities)
                for pid,birth in surviving_processes(identities).items():kill_owned(pid,birth)
                process.wait(timeout=max(.001,cleanup_end-time.monotonic()));returncode=process.returncode
            except BaseException as exc:errors.append('cleanup:'+type(exc).__name__)
        try:survivors=surviving_processes(identities)
        except BaseException as exc:survivors={'unknown':True};errors.append('cleanup:'+type(exc).__name__)
        observed=time.monotonic()
        clean=(not survivors and (process is None or bool(identities) and process.poll() is not None)
            and observed<cleanup_end and not any(e.startswith('cleanup:') for e in errors))
    return dict(schema='harbor-d54-scorer-child-owner-v1',reason=reason,started_monotonic=started,
        original_session_deadline_monotonic=deadline,cleanup_started_monotonic=cleanup_started,
        cleanup_deadline_monotonic=cleanup_end,process_stop_observed_monotonic=observed,
        child_processes={str(k):v for k,v in identities.items()},surviving_processes=survivors,
        returncode=returncode,errors=errors,cleanup_confirmed=clean,feedback_authorized=False,
        resource_release_confirmed=False,log_operational_bytes=LOG_BYTES)


def run(value):
    worker.validate_request(value)
    if os.getuid()!=1000 or os.getgid()!=1000:raise ContractError('D54 scorer owner requires the allocated support role')
    directory=control.plain('/workspace/control/scorer-owner-'+value['request_nonce'])
    directory.mkdir();request=directory/'request.json';control.publish(request,value)
    deadline=min(time.monotonic()+value['remaining_seconds'],time.monotonic()+value['expires_at_unix']-time.time())
    if value['schema']==worker.REMOTE_SCHEMA:deadline=min(deadline,value['session_deadline_monotonic'])
    previous={sig:signal.getsignal(sig) for sig in (signal.SIGTERM,signal.SIGINT)};cancelled=[False]
    for sig in previous:signal.signal(sig,lambda *_:cancelled.__setitem__(0,True))
    argv,env=control.command('support');index=argv.index('-m')
    argv=argv[:index]+['-c',worker.program(),str(request),digest(value)]
    try:
        result=own_child(argv,env,directory,deadline=deadline,
            cancelled=lambda:cancelled[0] or (directory/'cancel.json').exists()
                or (directory.parent/('scorer-launch-'+value['request_nonce'])/'cancel.json').exists()
                or not worker.remote_facade_alive(value))
        result.update(request_sha256=digest(value),lease_id=value['lease_id'],request_nonce=value['request_nonce'],
            owner_process=dict(pid=os.getpid(),start=control.process_start(os.getpid())))
        control.publish(directory/'finished.json',result)
        if not result['cleanup_confirmed'] or result['reason']!='completed':raise ContractError('D54 scorer did not complete within its original session')
        return result
    finally:
        for sig,handler in previous.items():signal.signal(sig,handler)


def program():
    source=Path(__file__).read_text()
    line='from . import d54_development_scoring_worker as worker,d54_native_control as control\n'
    if source.count(line)!=1:raise ContractError('D54 scorer owner import preimage changed')
    source=source.replace(line,'').replace('from .','from caesrbench.harbor.')
    child=worker.program();boundary='\nimport sys\nvalue=_read(sys.argv[1])\n'
    if child.count(boundary)!=1:raise ContractError('D54 fixed worker payload entry changed')
    declarations=child.split(boundary)[0]
    return ('import types\nworker=types.ModuleType("_d54_owned_scoring_worker")\n'
        'exec('+repr(declarations)+',worker.__dict__)\nworker.program=lambda:'+repr(child)+'\n'
        'control=types.ModuleType("_d54_owned_control")\nexec('+repr(Path(control.__file__).read_text())+',control.__dict__)\n'+source+
        '\nimport sys\nvalue=control.read(Path(sys.argv[1]))\n'
        'if digest(value)!=sys.argv[2] or value["payload_sources_sha256"]!='+repr(worker.payload_identity())+':raise ContractError("D54 owner request/source changed")\nrun(value)\n')
