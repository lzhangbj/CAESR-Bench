"""Persistent nonroot support facade process with no scientific fallback.

The exact development owner still must authenticate the launch and actual PID
exit. This process's final receipt explicitly cannot prove its own exit or Pod
release. Scientific and acceptance continuations remain closed in this version.
"""
import json
import math
import os
from pathlib import Path
import signal
import time

from .d54_development_mailbox import D54FacadeMailbox
from .d54_development_remote import D54RemoteFacadeSession
from .d54_development_remote_inputs import original_facade,validate
from .schema import ContractError,FileIdentity,digest

SCHEMA='harbor-d54-support-facade-launch-v1'
PROJECT_SCHEMA='harbor-d54-support-facade-launch-v2'
HISTORY_SCHEMA='harbor-d54-support-facade-launch-v3'


def run(request,*,expected_payload_sha256):
    if os.getuid()!=1000 or os.getgid()!=1000:raise ContractError('D54 facade must live in the original nonroot support role')
    keys={'schema','nonce','lease_id','payload_sha256','inputs_sha256','inputs','setup_seconds'}
    projected=type(request) is dict and request.get('schema') in (PROJECT_SCHEMA,HISTORY_SCHEMA)
    if projected:keys|={'partition'}
    if type(request) is dict and request.get('schema')==HISTORY_SCHEMA:keys|={'scorer_sources','submission_protection'}
    if (type(request) is not dict or set(request)!=keys or request['schema'] not in (SCHEMA,PROJECT_SCHEMA,HISTORY_SCHEMA)
            or request['payload_sha256']!=expected_payload_sha256 or digest(request['inputs'])!=request['inputs_sha256']
            or type(request['lease_id']) is not str or not request['lease_id']
            or type(request['setup_seconds']) not in (int,float) or not math.isfinite(request['setup_seconds'])
            or not 0<request['setup_seconds']<=3600):
        raise ContractError('Exact bound D54 support facade launch required')
    nonce=request['nonce']
    if type(nonce) is not str or len(nonce)!=32 or any(c not in '0123456789abcdef' for c in nonce):
        raise ContractError('Exact D54 facade launch nonce required')
    value=validate(request['inputs']);root=Path('/workspace');end=time.monotonic()+request['setup_seconds']
    if projected:
        from .d54_development_remote_projection import validate_partition
        validate_partition(request['partition'])
        if request['schema']==HISTORY_SCHEMA:
            from .d54_development_remote import validate_scorer_sources
            validate_scorer_sources(request['scorer_sources'])
            from .d54_development_submission import protection
            protection(request['submission_protection'])
    cancelled=[False];previous={sig:signal.getsignal(sig) for sig in (signal.SIGTERM,signal.SIGINT)}
    def cancel(*_):cancelled[0]=True
    for sig in previous:signal.signal(sig,cancel)
    mailbox=None;session=None;reason='failed';error=None
    try:
        facade=original_facade(root,value,end=end)
        if cancelled[0]:raise ContractError('D54 facade cancelled during static preparation')
        mailbox=D54FacadeMailbox(root/'control'/('facade-'+nonce),nonce=nonce,
            context_sha256=value['context_sha256'],payload_sha256=expected_payload_sha256,
            owner_scope=dict(lease_id=request['lease_id'],launch_sha256=digest(request)))
        while session is None:
            with mailbox.transaction() as acquired:
                if acquired:session=D54RemoteFacadeSession(facade,mailbox,support_work=root,
                    **(dict(projection_inputs=value,partition=request['partition']) if projected else {}),
                    **(dict(scorer_sources=request['scorer_sources'],submission_protection=request['submission_protection']) if request['schema']==HISTORY_SCHEMA else {}))
            if cancelled[0] or time.monotonic()>=end:raise TimeoutError('D54 facade setup ended before static readiness')
            if session is None:time.sleep(.01)
        while True:
            now=time.monotonic()
            if cancelled[0]:reason='cancelled';break
            deadline=end if session.deadline is None else session.deadline.end
            if now>=deadline:reason='expired';break
            with mailbox.transaction() as acquired:
                if acquired:
                    if mailbox.pending is not None:
                        if (mailbox.root/'ack.json').exists():mailbox.acknowledge()
                    elif (mailbox.root/'request.json').exists():
                        session.handle_next()
                        if session.closed:reason='cancelled';break
            time.sleep(min(.02,max(0.,deadline-time.monotonic())))
        return dict(reason=reason,process_exit_confirmed=False,resource_release_confirmed=False)
    except BaseException as exc:
        error=dict(type=type(exc).__name__,message=str(exc)[:4096])
        if isinstance(exc,TimeoutError):reason='expired'
        raise
    finally:
        if session is not None:session.facade.cancel();session.closed=True
        if mailbox is not None:
            # A transport process can be observing the terminal publication.
            # This bounded bookkeeping wait never resumes original activity.
            publish_end=time.monotonic()+1
            while True:
                with mailbox.transaction() as acquired:
                    if acquired:
                        if not mailbox.closed:mailbox.close(reason)
                        mailbox.publish('worker-finished.json',dict(schema=SCHEMA,launch_sha256=digest(request),
                            worker_process=mailbox.claim['worker_process'],reason=reason,error=error,
                            finished_monotonic=time.monotonic(),process_exit_confirmed=False,resource_release_confirmed=False))
                        break
                if time.monotonic()>=publish_end:raise ContractError('D54 facade terminal publication lock unavailable; independent cleanup required')
                time.sleep(.01)
        for sig,handler in previous.items():signal.signal(sig,handler)


def main(*,payload_sha256):
    import sys
    if len(sys.argv)!=3:raise ContractError('D54 support facade needs a fixed request and expected SHA')
    path=Path(sys.argv[1])
    if (not path.is_absolute() or path.parent!=Path('/workspace/control') or not path.name.startswith('facade-launch-')
            or not path.name.endswith('.json') or path.is_symlink() or path.stat().st_size>4*1024**2):
        raise ContractError('D54 support facade launch must remain in its declared control volume')
    FileIdentity(path.name,sys.argv[2]).verify(path.parent)
    from .d54_native_install import _json
    value=_json(path.read_bytes())
    if path.name!='facade-launch-'+value.get('nonce','')+'.json' or digest(value)!=sys.argv[2]:
        raise ContractError('D54 support facade launch identity changed')
    run(value,expected_payload_sha256=payload_sha256)
