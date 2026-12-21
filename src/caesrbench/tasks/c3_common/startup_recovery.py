"""Maintainer-only recovery before activation; never replay policy actions."""
from copy import deepcopy
import json


class RendererStartupError(RuntimeError):
    """This allocation failed renderer readiness before the active clock."""


def simulator_gpu(report):
    rows=report.get('allocations',{}).get('simulator',{}).get('gpu',[])
    if len(rows)!=1:
        raise RuntimeError('Expected one identified simulator GPU')
    identity=rows[0].split(',')[0].strip()
    if not identity.startswith('GPU-'):
        raise RuntimeError('Simulator GPU UUID unavailable')
    return identity


def reject_failed_gpu(session):
    identity=simulator_gpu(session.report)
    session.report['simulator_gpu_uuid']=identity
    if identity in session.failed_startup_gpus:
        raise RendererStartupError('Previously failed simulator GPU rejected before renderer startup')


async def prepare_with_retries(session, *, attempts, start_proxy):
    if type(attempts) is not int or not 1<=attempts<=3:
        raise ValueError('Renderer startup permits one to three attempts')
    history=[]
    for index in range(1,attempts+1):
        try:
            value=await session._prepare_once(start_proxy=start_proxy)
        except BaseException as exc:
            # _prepare_once owns diagnostic capture and cleanup, even on cancellation.
            record=deepcopy(session.report)
            record.update(attempt=index,status='failed',error_type=type(exc).__name__,error=str(exc))
            identity=record.get('simulator_gpu_uuid')
            if isinstance(exc,RendererStartupError) and identity:
                session.failed_startup_gpus.add(identity)
            history.append(record)
            retry=(isinstance(exc,RendererStartupError) and index<attempts
                   and record.get('cleanup_confirmed') is True)
            _save(session,history)
            if not retry:raise
            session._replace_startup_allocation(index+1)
        else:
            record=deepcopy(session.report);record.update(attempt=index,status='prepared')
            history.append(record)
            _save(session,history)
            return value


def _save(session,history):
    root=session.directory/'startup-attempts';root.mkdir(exist_ok=True)
    for row in history:
        (root/f"attempt-{row['attempt']:02d}.json").write_text(json.dumps(row,indent=2,default=str)+'\n')
    session.report['startup_recovery']=dict(max_attempts=session.render_startup_attempts,
        attempts=len(history),failed_gpu_uuids=sorted(session.failed_startup_gpus),
        outcomes=[dict(attempt=r['attempt'],status=r['status'],gpu_uuid=r.get('simulator_gpu_uuid'),
                       cleanup_confirmed=r.get('cleanup_confirmed')) for r in history])
    session._record()


async def prepare_startup(session, *, start_proxy):
    """C3 startup state machine; retries never cross the activation boundary."""
    import asyncio
    import time
    from .startup_contract import StartupError, write_report
    from .startup_controller import select_replacement
    from .startup_queue import startup_timeout
    session.startup_deadline = time.monotonic()+session.startup_spec.total_seconds
    history = []
    for attempt in range(1, session.render_startup_attempts+1):
        attempt_began = time.monotonic()
        session.report.update(startup_id=session.startup_id, attempt=attempt, status='allocating')
        session._record()
        error = None
        try:
            seconds = min(session.startup_spec.attempt_seconds, session.startup_deadline-time.monotonic())
            if seconds <= 0:
                raise StartupError('Total startup deadline exhausted', category='startup_timeout')
            async with startup_timeout(session, seconds):
                await session._prepare_once(start_proxy=start_proxy)
        except BaseException as exc:
            error = exc
            # Also covers cancellation during setup before _prepare_once's try.
            if session.report.get('cleanup_confirmed') is not True:
                try:
                    await asyncio.wait_for(session.close(), timeout=90)
                except BaseException as cleanup:
                    session.report.update(cleanup_confirmed=False, cleanup_error=type(cleanup).__name__)
            category = controller_failure_category(session, exc)
            if session.activation_attempted:
                category = 'activation_uncertain'
            session.report.update(status='startup_failed', score=None, failure_category=category,
                                  error_type=type(exc).__name__, error=str(exc),
                                  stage=getattr(exc, 'stage', None))
            retry = (isinstance(exc, StartupError) and exc.retryable and not session.activation_attempted
                     and session.report.get('cleanup_confirmed') is True
                     and attempt < session.render_startup_attempts
                     and time.monotonic() < session.startup_deadline)
            if isinstance(exc, StartupError) and exc.retryable and not session.activation_attempted:
                identity = session.report.get('allocations', {}).get('simulator', {})
                if identity.get('node') and identity.get('system_uuid'):
                    session.failed_startup_nodes.add(identity['node'])
                    session.failed_startup_systems.add(identity['system_uuid'])
                else:
                    retry = False
            session.report['retry_planned'] = retry
        else:
            retry = False
        session.report['startup_attempt_elapsed_s'] = time.monotonic()-attempt_began
        history.append(deepcopy(session.report))
        write_report(session.directory/'startup-attempts'/f'attempt-{attempt:02d}.json', history[-1])
        session.report['startup_recovery'] = dict(startup_id=session.startup_id, attempts=len(history),
            max_attempts=session.render_startup_attempts, failed_nodes=sorted(session.failed_startup_nodes),
            failed_systems=sorted(session.failed_startup_systems),
            outcomes=[dict(attempt=i+1,status=r['status'],node=r.get('allocations',{}).get('simulator',{}).get('node'),
                           cleanup_confirmed=r.get('cleanup_confirmed')) for i,r in enumerate(history)])
        session._record()
        if error is None:
            return session.report
        if not retry:
            raise error
        try:
            await asyncio.wait_for(select_replacement(session), timeout=min(30, max(.01, session.startup_deadline-time.monotonic())))
        except BaseException as exc:
            session.report.update(status='startup_failed', score=None, replacement_error=str(exc),
                                  failure_category=getattr(exc, 'category', 'scheduling'))
            session._record()
            raise
        session._replace_startup_allocation(attempt+1)


def controller_failure_category(session, exc):
    import asyncio
    from .startup_contract import StartupError
    from caesrbench.runtime.kubernetes_backend import BackendError, BackendTransportError
    if isinstance(exc, StartupError):
        return exc.category
    if isinstance(exc, asyncio.CancelledError):
        return 'cancelled'
    if isinstance(exc, FileNotFoundError):
        return 'configuration'
    if isinstance(exc, BackendTransportError):
        return 'transport'
    if isinstance(exc, (BackendError, TimeoutError)) and not session.report.get('allocations'):
        for role in ('agent','simulator'):
            sandbox = getattr(session, role, None)
            path = getattr(sandbox, 'directory', session.directory)/'last-startup-status.json'
            if path.exists():
                row = json.loads(path.read_text())
                if row.get('status', {}).get('phase') == 'Pending':
                    return 'scheduling'
    if isinstance(exc, TimeoutError):
        return 'startup_timeout'
    return 'implementation'


async def classify_setup_gpu_failure(session, exc):
    """Attribute only explicit trusted driver failures to an owned simulator Pod."""
    from .startup_contract import StartupError
    from caesrbench.runtime.kubernetes_backend import BackendError
    if isinstance(exc, StartupError) or not isinstance(exc, BackendError) or session.activation_attempted:
        return exc
    if session.report.get('provisioning_failure_role') != 'simulator':
        return exc
    message = str(exc).lower()
    if not any(x in message for x in ('cuda_error_unknown', 'failed to initialize nvml', 'egl_not_initialized')):
        return exc
    sandbox = session.simulator
    path = sandbox.directory/'running.json'
    if not path.exists():
        return exc
    pod = json.loads(path.read_text())
    metadata = pod.get('metadata', {})
    node = pod.get('spec', {}).get('nodeName')
    if not node or metadata.get('uid') != sandbox.uid or metadata.get('name') != sandbox.name:
        return exc
    details = await sandbox._api('/api/v1/nodes/'+node)
    system = details.get('status', {}).get('nodeInfo', {}).get('systemUUID')
    if not system:
        return exc
    session.report.setdefault('allocations', {})['simulator'] = dict(
        node=node, system_uuid=system, pod_uid=sandbox.uid, pod_name=sandbox.name,
        identity_scope='owned allocation; GPU initialization did not complete')
    return StartupError(str(exc), category='gpu_context', stage='environment')
