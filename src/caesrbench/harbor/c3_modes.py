"""C3 online/replay/policy mode handoffs, explicitly model-free recording only.

Native reports and scientific task helpers remain unchanged. These are not
artifact-registry judges, native launch authorization, or qualified transports.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
import hashlib
import inspect
import json
from pathlib import Path
import time

from . import RUNTIME_CONTRACT_VERSION
from .c3_session import C3Session,C3SessionRequest,C3Admission,_write,_root
from .lifecycle import AcceptedArtifact,CandidateSubmissionError,_walk,accept_artifact
from .pipeline import StageHandoff,ReleasedDevelopment
from .schema import ContractError,FileIdentity,canonical_bytes,digest,relative_path


class C3ModeFailure(ContractError):
    def __init__(self, message, receipt):
        super().__init__(message);self.receipt=receipt


@dataclass(frozen=True)
class C3ModeHandoff(StageHandoff):
    def verify(self):
        value=super().verify()
        if (value.get('schema')!='harbor-c3-mode-handoff-v1'
                or value.get('scope')!='model_free_recording' or value.get('production_transport') is not False
                or value.get('primary_score') is not None or value.get('mode') not in ('online','replay','policy')
                or not value.get('context_sha256') or not value.get('session_id')
                or value.get('pair_cleanup',{}).get('cleanup_confirmed') is not True):
            raise ContractError('C3 mode handoff identity or cleanup is incomplete')
        if value['mode']=='online' and value.get('accepted_receipt_sha256') is not None:
            raise ContractError('An online terminal must not fabricate acceptance')
        return value


class OnlineTerminalReceipt(C3ModeHandoff):
    def verify(self):
        value=super().verify()
        if value['mode']!='online' or value['case_id']!='live_episode':
            raise ContractError('Single online episode terminal required')
        return value


def _report_limits(request):
    if request.mode=='online':
        from .tasks.d7 import TASKS
        return {'world-result.json':1024**2,'world-audit.json':TASKS[request.binding.task_id].audit_mib*1024**2,
                'world-diagnostics.json':4*1024**2,'world-timing.json':64*1024}
    return {'replay.json' if request.mode=='replay' else 'case.json':4*1024**2}


def read_native_reports(handoff):
    receipt=handoff.verify();reports={}
    def pairs(rows):
        result={}
        for key,value in rows:
            if key in result:raise ContractError('Duplicate native report JSON key')
            result[key]=value
        return result
    for name,limit in receipt['report_limits'].items():
        if name not in receipt['outputs']:continue
        path=handoff.directory/'outputs'/name
        with path.open('rb') as stream:raw=stream.read(limit+1)
        if len(raw)>limit:raise ContractError('C3 native report exceeds controller read bound')
        value=json.loads(raw,object_pairs_hook=pairs)
        canonical_bytes(value)
        if not isinstance(value,dict):raise ContractError('Native C3 report must be an object')
        reports[name]=value
    return reports


async def _finish(session, reason, *, extra=None, expected_reports=None):
    request=session.request
    terminal=await session.finalize(reason)
    folder=session.directory/'handoff';folder.mkdir()
    transfer_end=session.clock()+request.controls.transfer_seconds
    collection=await session.collect(folder/'outputs')
    if (collection.get('session_id')!=session.session_id or collection.get('context_sha256')!=request.context.sha256
            or collection.get('last_complete_action')!=terminal.get('last_complete_action')):
        raise ContractError('C3 collection differs from the last complete trusted terminal')
    metadata={}
    files=_walk(folder/'outputs',max_bytes=None,max_entries=None,protection=request.controls.transfer,metadata=metadata)
    limits=_report_limits(request)
    required={'world-result.json','world-audit.json'} if request.mode=='online' else set(limits)
    if not required<=set(files) or not set(files)<=set(limits):
        raise ContractError('C3 collector must provide the exact native mode outputs')
    if any((folder/'outputs'/name).stat().st_size>limits[name] for name in files):
        raise ContractError('C3 native output exceeds its separate transfer bound')
    for name,expected in (expected_reports or {}).items():
        if name not in files or canonical_bytes(json.loads((folder/'outputs'/name).read_bytes()))!=canonical_bytes(expected):
            raise ContractError('Collected C3 report differs from the original evaluated report')
    if session.clock()>=transfer_end:raise TimeoutError('C3 output inventory exceeded the transfer deadline')
    cleanup=await session.close()
    if cleanup['cleanup_confirmed'] is not True:raise ContractError('No C3 result before every resource is released')
    from .d41 import _summary_protection
    with _summary_protection(request.summary_seconds):
        session.verify_inputs()
        after_metadata={}
        if (_walk(folder/'outputs',max_bytes=None,max_entries=None,protection=request.controls.transfer,
                  metadata=after_metadata)!=files or after_metadata!=metadata):
            raise ContractError('C3 native outputs changed while resources were being released')
        for name in files:(folder/'outputs'/name).chmod(0o444|metadata[name]['executable_bits'])
        receipt=dict(schema='harbor-c3-mode-handoff-v1',schema_version=RUNTIME_CONTRACT_VERSION,
            scope='model_free_recording',production_transport=False,primary_score=None,mode=request.mode,
            task_id=request.binding.task_id,case_id=request.case_id,binding_sha256=request.binding.sha256,
            profile_sha256=request.profile.sha256,context_sha256=request.context.sha256,
            accepted_receipt_sha256=request.accepted.receipt_sha256 if request.accepted else None,
            session_id=session.session_id,clock=session.active_clock.wire,
            deadline_monotonic=session.active_clock.deadline.end,status='completed',cleanup_confirmed=True,
            terminal=terminal,collection=collection,pair_cleanup=cleanup,
            resources=[dict(uid=r.uid,workspace_id=r.workspace_id,worker=r.worker,role=r.role) for r in session.owned.values()],
            outputs=files,outputs_metadata=metadata,transfer_protection=request.controls.transfer.to_dict(),
            report_limits=limits,mode_evidence=extra or {})
        native=getattr(session,'production_transport',False)
        if native:
            from .c3_native_backend import NativeC3Backend
            from .c3_native_handoff import NativeC3ModeHandoff,NativeOnlineTerminalReceipt
            from .c3_agent_backend import NativeC3AgentBackend
            if type(session.backend) not in (NativeC3Backend,NativeC3AgentBackend):raise ContractError('Native handoff requires exact backend')
            if type(session.backend) is NativeC3AgentBackend:
                session.backend.finish_provenance.verify(session)
            proof=cleanup.get('resources',{}).get('native_evidence')
            if not proof:raise ContractError('Native handoff requires independent ownership proof')
            receipt.update(schema='harbor-c3-native-mode-handoff-v1',scope='cluster_diagnostic',
                production_transport=True,native_evidence=proof)
        _write(folder/'receipt.json',receipt)
        kind=(NativeOnlineTerminalReceipt if request.mode=='online' else NativeC3ModeHandoff) if native else (OnlineTerminalReceipt if request.mode=='online' else C3ModeHandoff)
        handoff=kind(folder,
            hashlib.sha256((folder/'receipt.json').read_bytes()).hexdigest())
        handoff.verify()
        return handoff


async def _fail(session, error):
    cleanup=await session.close()
    receipt=dict(status='cancelled' if isinstance(error,asyncio.CancelledError) else 'infrastructure_error',
        error_type=type(error).__name__,primary_score=None,cleanup=cleanup,session_id=session.session_id,
        scope=getattr(session,'scope','model_free_recording'),production_transport=getattr(session,'production_transport',False))
    if not (session.directory/'failure.json').exists():_write(session.directory/'failure.json',receipt)
    if isinstance(error,asyncio.CancelledError):raise error
    raise C3ModeFailure('C3 mode incomplete; no candidate zero is inferred',receipt) from error


async def _cancel_join(tasks, seconds):
    pending={task for task in tasks if not task.done()}
    for task in pending:
        if not task.cancelling():task.cancel()
    if pending:
        _,pending=await asyncio.wait(pending,timeout=seconds)
    for task in tasks:
        if task.done():
            try:task.result()
            except BaseException:pass
    if pending:raise ContractError('C3 pending driver did not stop; controller termination required')


async def run_online(request, driver, *, admission, backend, directory,
                     clock=time.monotonic, wall_clock=time.time, status_interval=0.05):
    """One live episode, no accepted artifact, all five D7 tasks watch termination."""
    if request.mode!='online' or not callable(driver):raise ContractError('Online request and explicit trusted driver required')
    from caesrbench.tasks.c3_common.online_runner import wait_live_operation,OnlineEpisodeEnded
    session=C3Session(request,admission=admission,backend=backend,directory=directory,clock=clock,wall_clock=wall_clock)
    tasks=[]
    try:
        await session.prepare();await session.activate(session.new_clock())
        pending=asyncio.create_task(driver(session));tasks.append(pending)
        watcher=asyncio.create_task(wait_live_operation(pending,session,interval=status_interval));tasks.append(watcher)
        for task in tasks:session.register_local_task(task)
        done,_=await asyncio.wait({watcher},timeout=session.remaining())
        reason='stage_timeout'
        if done:
            try:
                result=watcher.result()
                reason=result.get('reason','finish') if isinstance(result,dict) else 'finish'
            except OnlineEpisodeEnded as end:
                if end.status.get('valid') is not True:raise ContractError('Online terminal validity unknown')
                reason=end.status['reason']
            except TimeoutError:
                if session.remaining()>0:raise
                reason='stage_timeout'
        await _cancel_join(tasks,request.controls.cleanup_seconds)
        if session.remaining()<=0:reason='stage_timeout'
        return await _finish(session,reason)
    except BaseException as exc:
        try:await _cancel_join(tasks,request.controls.cleanup_seconds)
        except BaseException as join_error:
            if not isinstance(exc,asyncio.CancelledError):exc=join_error
        return await _fail(session,exc)


@dataclass(frozen=True)
class C3FrozenArtifact:
    accepted: AcceptedArtifact
    native_directory: Path
    native_receipt: FileIdentity
    binding_sha256: str
    context_sha256: str

    def verify(self,request):
        if (self.binding_sha256!=request.binding.sha256 or self.context_sha256!=request.context.sha256
                or request.accepted is not None and self.accepted!=request.accepted):
            raise ContractError('C3 frozen acceptance/context identity mismatch')
        receipt=self.accepted.verify();self.native_receipt.verify(self.native_directory)
        if (receipt['binding_sha256'],receipt['profile_sha256'])!=(request.binding.sha256,request.profile.sha256):
            raise ContractError('Shared acceptance differs from C3 scientific binding')
        native=json.loads((self.native_directory/self.native_receipt.path).read_text())
        if native.get('profile')!=request.profile.data['profile']:raise ContractError('Native freeze profile differs')
        from caesrbench.tasks.c3_common.artifact_identity import validate
        validate(native,request.profile.data['profile'],context=request.context.native)
        expected={r['path']:r['sha256'] for r in receipt['files']}
        actual=native.get('files')
        if isinstance(actual,list):actual={r['path']:r['sha256'] for r in actual}
        if actual!=expected:raise ContractError('Native freeze inventory differs from shared acceptance')
        observed=_walk(self.native_directory,max_bytes=None,max_entries=None,protection=request.controls.transfer)
        if observed!={**expected,self.native_receipt.path:self.native_receipt.sha256}:
            raise ContractError('Native freeze contains missing or undeclared bytes')
        return native


def _candidate_identity(session, directory):
    metadata = {}
    def check_active():
        if session.remaining() <= 0:
            raise TimeoutError('Original C3 deadline expired during validation')
    files = _walk(Path(directory), max_bytes=None, max_entries=None,
        protection=session.request.controls.transfer, metadata=metadata,
        check_active=check_active)
    check_active()
    return files, metadata


def validate_candidate(session, validator, directory):
    """Classify only a stable original-validator verdict as repairable.

    Both content and executable/directory metadata are checked, including on
    rejection. A validator that changes its input cannot authorize recovery.
    """
    from .adapters import ValidationResult
    before = _candidate_identity(session,directory)
    result = validator(directory)
    if _candidate_identity(session,directory) != before:
        raise ContractError('C3 candidate changed during validation')
    if type(result) is not ValidationResult:
        raise ContractError('Original C3 validator returned no ValidationResult')
    if result.valid is not True:
        import re
        reasons = []
        left = 512
        for reason in result.reasons[:3]:
            if type(reason) is not str:
                continue
            # Only an original validator's explicit verdict reaches feedback.
            # Strip host paths and control whitespace; never forward exceptions.
            reason = re.sub(r"(?<![A-Za-z0-9_])/[^\s\"'\[\](),;:]+", '<candidate-path>', reason)
            reason = ' '.join(reason.split())[:left]
            if reason:
                reasons.append(reason)
                left -= len(reason)
        rejection = CandidateSubmissionError('Original C3 validator rejected the stable candidate')
        rejection.candidate_reasons = tuple(reasons)
        raise rejection
    return result


class _PreparationSession:
    """Private freeze state for a controller copy; never a resource owner.

    The same original clock is borrowed, never issued or extended. No release,
    execute or backend API exists on this view. Its writer proof applies only
    to the controller-owned snapshot, not to the still-live guest/proxy.
    """
    def __init__(self, owner):
        self.request = owner.request
        self.active_clock = owner.active_clock
        self.clock = owner.clock
        self.wall_clock = owner.wall_clock
        self.remaining = owner.remaining
        self.state = 'active'


@dataclass(frozen=True)
class PreparedC3Submission:
    """Private complete freeze awaiting real guest quiescence and publication."""
    owner: C3Session
    original_clock: object
    request_sha256: str
    directory: Path
    source: Path
    source_identity: tuple
    frozen: C3FrozenArtifact

    def publish(self, destination, *, writers_stopped):
        owner = self.owner
        if (type(owner) is not C3Session or owner.state != 'active'
                or owner.active_clock is not self.original_clock
                or owner.request.sha256 != self.request_sha256
                or writers_stopped() is not True):
            raise ContractError('Prepared C3 submission lost original owner/clock/quiescence')
        if owner.remaining() <= 0:
            raise TimeoutError('Original C3 deadline expired before publication')
        if _candidate_identity(owner,self.source) != self.source_identity:
            raise ContractError('Prepared C3 source changed before publication')
        self.frozen.verify(owner.request)
        destination = _root(destination)
        if destination.exists() or destination.is_symlink():
            raise ContractError('Fresh C3 publication directory required')
        self.directory.rename(destination)
        frozen = replace(self.frozen,
            accepted=replace(self.frozen.accepted, directory=destination/'accepted'),
            native_directory=destination/'native')
        # Verify after promotion, before changing actual session state. No task
        # validator runs here: the complete original acceptance already ran on
        # exactly these private bytes, including its final validator invocation.
        frozen.verify(owner.request)
        if owner.remaining() <= 0:
            raise TimeoutError('Original C3 deadline expired during publication')
        owner.state = 'frozen'
        return frozen


def prepare_submission(session, adapter, *, source, destination):
    """Run the full original freeze in a private, guest-inaccessible directory.

    The provisional acceptance receipt is never attached to the actual session
    or released to replay/policy. Publication additionally requires real writer
    quiescence and verification of these exact accepted/native bytes.
    """
    if type(session) is not C3Session or session.state != 'active':
        raise ContractError('Original active C3 session required for preparation')
    view = _PreparationSession(session)
    identity = _candidate_identity(view,source)
    try:
        frozen = adapter.freeze(view, source=source, destination=destination,
            stop_writers=lambda: True)  # Only the controller copy has no writers.
    except CandidateSubmissionError:
        if _candidate_identity(view,source) != identity:
            raise ContractError('Rejected C3 source changed during freeze')
        raise
    if _candidate_identity(view,source) != identity:
        raise ContractError('Prepared C3 source changed during freeze')
    frozen.verify(session.request)
    return PreparedC3Submission(session, session.active_clock, session.request.sha256,
        Path(destination), Path(source), identity, frozen)


def freeze_submission(session, *, source, destination, allowlist, validator, native_freezer,
                      stop_writers, max_bytes, max_entries):
    """Freeze an exact selected snapshot; native receipt stays outside candidate files.

    Failure never manufactures acceptance or renews the development clock. Writer
    resumption is deliberately unsupported until a real transport proves it.
    """
    import os,stat
    request=session.request
    if request.mode!='development' or session.state!='active':raise ContractError('Explicit active D8/D9 development required')
    if not callable(validator) or not callable(native_freezer) or not callable(stop_writers):
        raise ContractError('Native validation/freezer and writer quiescence callbacks required')
    source,destination=_root(source),_root(destination)
    if destination.exists():raise ContractError('Fresh C3 acceptance directory required')
    names=tuple(allowlist)
    if not names or len(set(names))!=len(names):raise ContractError('Explicit unique native candidate file allowlist required')
    for name in names:
        relative_path(name)
        if name in ('freeze.json','freeze_receipt.json'):raise ContractError('Native freeze metadata is not candidate content')
    if request.context.mode=='replay':
        if max_bytes is not None or max_entries is not None:
            raise ContractError('D8 uses original native per-file/row limits and separate finite transfer protection')
    else:
        limits=request.profile.data['limits']
        if (max_bytes,max_entries)!=(limits['submission_bytes'],limits['max_entries']):
            raise ContractError('Policy shared freeze must preserve the original tree limits')
    if stop_writers() is not True:raise ContractError('C3 writer quiescence unconfirmed')
    session.state='freezing'
    destination.mkdir(parents=True)
    selected=destination/'selected';selected.mkdir()
    try:
        if request.context.mode=='policy':
            inventory=_walk(source,max_bytes=max_bytes,max_entries=max_entries,protection=request.controls.transfer)
            if set(inventory)!=set(names):raise ContractError('Policy freeze must select the complete original program tree')
        # The shared copier enforces file type/link and complete transfer bounds.
        # Projection into a new trusted directory preserves custom action names.
        total=0
        for name in names:
            if session.remaining()<=0:raise TimeoutError('Development deadline expired during file selection')
            path=source/name
            if any(p.is_symlink() for p in (path,*path.parents)) or not path.is_file():raise ContractError('Regular unlinked submission input required')
            target=selected/name;target.parent.mkdir(parents=True,exist_ok=True)
            with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW),'rb') as src,target.open('xb') as dst:
                info=os.fstat(src.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:raise ContractError('Regular unlinked candidate required')
                while chunk:=src.read(1024**2):
                    total+=len(chunk)
                    if total>request.controls.transfer.max_bytes:raise ContractError('C3 candidate exceeds controller transfer protection')
                    if session.remaining()<=0:raise TimeoutError('Development deadline expired during selection')
                    dst.write(chunk)
            target.chmod(0o755 if info.st_mode & 0o111 else 0o644)
        native_path=destination/'native'
        native=native_freezer(selected,native_path,context=request.context.native)
        if inspect.isawaitable(native):raise ContractError('Native freeze is a synchronous trusted static operation')
        native_name='freeze.json' if request.context.mode=='replay' else 'freeze_receipt.json'
        native_id=FileIdentity(native_name,hashlib.sha256((native_path/native_name).read_bytes()).hexdigest())
        from caesrbench.tasks.c3_common.artifact_identity import validate
        if json.loads((native_path/native_name).read_text())!=native:raise ContractError('Native freezer return and stored receipt differ')
        validate(native,request.profile.data['profile'],context=request.context.native)
        expected=_walk(selected,max_bytes=max_bytes,max_entries=max_entries,protection=request.controls.transfer)
        native_files=native.get('files')
        if isinstance(native_files,list):native_files={r['path']:r['sha256'] for r in native_files}
        if native_files!=expected or _walk(native_path,max_bytes=None,max_entries=None,
                protection=request.controls.transfer)!={**expected,native_name:native_id.sha256}:
            raise ContractError('Native freeze must bind exactly the selected candidate before acceptance')
        accepted=accept_artifact(selected,destination/'accepted',task_id=request.binding.task_id,
            profile_sha256=request.profile.sha256,binding_sha256=request.binding.sha256,
            deadline=session.active_clock.deadline,stop_writers=lambda:True,
            validator=lambda path:validate_candidate(session,validator,path),
            max_bytes=max_bytes,max_entries=max_entries,protection=request.controls.transfer,
            clock=session.clock,wall_clock=session.wall_clock)
        frozen=C3FrozenArtifact(accepted,native_path,native_id,request.binding.sha256,request.context.sha256)
        frozen.verify(request)
        session.state='frozen';return frozen
    except BaseException:
        session.state='submission_failed_writers_stopped'
        raise


async def release_frozen_development(session, frozen):
    frozen.verify(session.request)
    if session.state!='frozen':raise ContractError('Only a successfully frozen development can be released')
    cleanup=await session.close()
    if cleanup['cleanup_confirmed'] is not True:raise ContractError('Both development resources must be released')
    return ReleasedDevelopment(session.request.binding.sha256,frozen.accepted.receipt_sha256,cleanup)


async def run_replay(request, frozen, replayer, *, admission, backend, directory,
                     clock=time.monotonic,wall_clock=time.time):
    """One fresh simulator; the original one/two replays share one 1200s clock.

    replayer(session, frozen, *, twice, deadline, context) must call the original
    task replay helper. It returns the unchanged c3-wave1-replay-v1 report.
    """
    if request.mode!='replay' or not isinstance(frozen,C3FrozenArtifact) or not callable(replayer):
        raise ContractError('Explicit replay request, native freeze and trusted replayer required')
    if not callable(getattr(backend,'record_native_report',None)):
        raise ContractError('Explicit recording report publisher required')
    frozen.verify(request)
    count=next(s.data['replay_count'] for s in request.profile.stages if s.stage_id=='replay')
    if count not in (1,2):raise ContractError('Explicit original replay multiplicity required')
    session=C3Session(request,admission=admission,backend=backend,directory=directory,clock=clock,wall_clock=wall_clock)
    try:
        await session.prepare();await session.activate(session.new_clock())
        native=await session._bounded(replayer(session,frozen,twice=count==2,
            deadline=session.active_clock.deadline,context=request.context.native),session.remaining())
        original=frozen.verify(request)
        if (not isinstance(native,dict) or native.get('schema_version')!='c3-wave1-replay-v1'
                or native.get('profile')!=request.profile.data['profile'] or native.get('task_id')!=request.binding.task_id
                or native.get('renderer','missing') is not None
                or native.get('frozen')!={'files':original['files'],'rows':original['rows']}
                or (count==2 and type(native.get('replay_bit_identical')) is not bool)
                or (count==1 and 'replay_bit_identical' in native)):
            raise ContractError('Original replay report count/identity/renderer differs from the frozen request')
        backend.record_native_report('replay.json',native)
        return await _finish(session,'replay_complete',extra=dict(replay_count=count,
            native_freeze_sha256=frozen.native_receipt.sha256,shared_replay_seconds=1200),expected_reports={'replay.json':native})
    except BaseException as exc:return await _fail(session,exc)


def run_original_policy_case(session, *, call, mailbox, options=None):
    """Original driver for recording or the exact reviewed native session type.

    Reset/first frame run *after* activation. A prepared response is handed into
    the original runner, avoiding a second reset. The opt-in case deadline makes
    its unchanged 60s init sublimit share the remaining case lifetime.
    No local PolicyProcess is ever constructed here.
    """
    from caesrbench.tasks.c3_common.wave1_policy_outer import run_case,SimulatorFailure
    if session.backend.recording_only is not True:
        from .c3_native_policy import NativePolicySession
        if type(session) is not NativePolicySession:
            raise ContractError('Active explicit recording or exact native policy session required')
        session.verify_native_scope()
    if session.request.mode!='policy' or session.state!='active':
        raise ContractError('Active explicit policy session required')
    options=dict(options or {})
    allowed={'seed','fault_disqualifies_success','batch_max_actions','terminal_notification','observation_options','feedback_config'}
    if set(options)-allowed:raise ContractError('Policy options cannot replace the case clock or private descriptor route')
    started=session.active_clock.started
    if session.remaining()<=0:raise TimeoutError('Policy case expired before reset')
    # Original task configure_observation is preserved before the original reset.
    observation_options=options.pop('observation_options',None)
    if observation_options is not None:
        configured=call('configure_observation',**observation_options)
        if not configured.get('ok'):raise SimulatorFailure('Observation configuration refused')
    prepared=call('__reset_case',case=session.request.case_id)
    if session.remaining()<=0:raise TimeoutError('Policy reset/first frame exhausted the case deadline')
    init_window=min(60.,session.remaining())
    elapsed=session.clock()-started
    limits=dict(lifetime_s=session.request.active_seconds,init_s=60.,callback_s=10.)
    # Only this trusted original-driver boundary can attest a stopped timeout.
    # A report field from an arbitrary evaluator cannot authorize late success.
    session._policy_timeout_terminal=None
    stopped=[];ended=[]
    class ObservedMailbox:
        def __getattr__(self,name):return getattr(mailbox,name)
        def __setattr__(self,name,value):setattr(mailbox,name,value)
        def close(self):
            began=session.clock()
            mailbox.close()  # exceptions deliberately propagate
            stopped.append((began,session.clock()))
    def observed_call(op,**fields):
        if op in ('step','execute') and session.remaining()<=0:
            raise SimulatorFailure('Policy action attempted after the case deadline')
        response=call(op,**fields)
        if op=='end_episode':ended.append(response)
        return response
    report=run_case(observed_call,ObservedMailbox(),case=session.request.case_id,limits=limits,started=started,
        clock=session.clock,shared_d9=True,prepared_response=prepared,
        case_deadline=session.active_clock.deadline.end,**options)
    report['harbor_case_clock']=dict(clock_id=session.active_clock.clock_id,init_limit_seconds=60,
        effective_init_seconds=init_window,callback_limit_seconds=10,case_seconds=1200,
        reset_first_frame_seconds=elapsed)
    completed=session.clock()
    terminal=report.get('terminal')
    if (report.get('status')=='policy_fault' and report.get('fault',{}).get('kind')=='policy_timeout'
            and isinstance(terminal,dict) and terminal.get('terminated') is True and 'score' in terminal
            and stopped and ended and isinstance(ended[-1],dict)
            and isinstance(ended[-1].get('terminal'),dict)
            and ended[-1]['terminal'].get('terminated') is True
            and completed-stopped[0][0]<session.request.controls.transfer_seconds
            and completed<session.active_clock.deadline.end+session.request.controls.transfer_seconds):
        session._policy_timeout_terminal=(report,digest(report),session.active_clock.clock_id,
            min(stopped[0][0],session.active_clock.deadline.end)+session.request.controls.transfer_seconds)
        session.state='terminal'  # no more candidate actions during terminal delivery
    return report


async def _bounded_policy_evaluation(session,evaluator,frozen):
    # Keep the asynchronous activity timeout: cancellation or a genuinely pending
    # evaluator is never converted to a score. Only a synchronous original driver
    # that has already stopped and collected its native terminal has this receipt.
    remaining=session.remaining()
    if remaining<=0:raise TimeoutError('Policy case expired before evaluation')
    session._policy_timeout_terminal=None
    allowance=remaining
    if getattr(session,'production_transport',False):
        from .c3_native_backend import NativeC3Backend,NativeC3BackendFactory
        if (type(session.backend) is not NativeC3Backend or getattr(evaluator,'__self__',None) is not session.backend.factory
                or getattr(evaluator,'__func__',None) is not NativeC3BackendFactory.driver):
            raise ContractError('Native policy collection exception requires its exact original driver')
        # Only terminal delivery extends past the activity deadline; each native
        # reset/init/action channel still checks the unchanged 1200-second clock.
        allowance+=session.request.controls.transfer_seconds
    async with asyncio.timeout(allowance):report=await evaluator(session,frozen)
    if session.remaining()<=0:
        proof=session._policy_timeout_terminal
        if (proof is None or report is not proof[0] or digest(report)!=proof[1]
                or proof[2]!=session.active_clock.clock_id or session.clock()>=proof[3]
                or session.state!='terminal'):
            raise TimeoutError('Policy evaluation completed after its original deadline without a stopped native terminal')
    return report


async def run_policy_case(request, frozen, evaluator, *, admission, backend, directory,
                          clock=time.monotonic,wall_clock=time.time,_forbidden_resources=None):
    if request.mode!='policy' or not isinstance(frozen,C3FrozenArtifact) or not callable(evaluator):
        raise ContractError('Explicit policy request, frozen program and trusted original evaluator required')
    if not callable(getattr(backend,'record_native_report',None)):
        raise ContractError('Explicit recording report publisher required')
    frozen.verify(request)
    session=C3Session(request,admission=admission,backend=backend,directory=directory,clock=clock,wall_clock=wall_clock)
    try:
        await session.prepare()
        if _forbidden_resources is not None:
            uids,workspaces=_forbidden_resources
            if any(r.uid in uids or r.workspace_id in workspaces for r in session.owned.values()):
                raise ContractError('Policy pair or writable workspace was used by an earlier case')
        await session.activate(session.new_clock())
        report=await _bounded_policy_evaluation(session,evaluator,frozen)
        frozen.verify(request)
        if (not isinstance(report,dict) or report.get('schema')!='c3-wave1-policy-case-v1'
                or report.get('case')!=request.case_id or not isinstance(report.get('terminal'),dict)
                or 'score' not in report['terminal']):
            raise ContractError('Original policy case lacks its trusted terminal; do not infer zero')
        backend.record_native_report('case.json',report)
        return await _finish(session,'policy_complete',extra=dict(native_freeze_sha256=frozen.native_receipt.sha256,
            reset_first_frame_init_callbacks_share_seconds=1200),expected_reports={'case.json':report})
    except BaseException as exc:return await _fail(session,exc)


async def run_policy_cases(requests, frozen, evaluator, *, admission, backend_factory, directory,
                           clock=time.monotonic,wall_clock=time.time):
    """The original six cases, serial fresh pairs and one unchanged policy."""
    requests=tuple(requests)
    if not requests or tuple(r.case_id for r in requests)!=requests[0].binding.case_ids:
        raise ContractError('Policy batch requires the complete original ordered six-case list')
    first=requests[0]
    if (len(requests)!=6 or any(r.mode!='policy' or r.binding.sha256!=first.binding.sha256
            or r.accepted!=first.accepted or r.context.sha256!=first.context.sha256 for r in requests)):
        raise ContractError('Every policy case must retain the same frozen program and contract')
    directory=_root(directory)
    if directory.exists():raise ContractError('Fresh C3 policy batch directory required')
    directory.mkdir(parents=True)
    handoffs=[];uids=set();workspaces=set();backends=[]
    for request in requests:
        frozen.verify(request)
        backend=backend_factory(request)
        if any(backend is previous for previous in backends):raise ContractError('Policy cases cannot reuse a session backend')
        backends.append(backend)
        handoff=await run_policy_case(request,frozen,evaluator,admission=admission,backend=backend,
            directory=directory/request.case_id,clock=clock,wall_clock=wall_clock,_forbidden_resources=(uids,workspaces))
        record=handoff.verify()
        next_uids={r['uid'] for r in record['resources']};next_workspaces={r['workspace_id'] for r in record['resources']}
        if next_uids & uids or next_workspaces & workspaces:
            raise ContractError('Policy cases must not reuse an allocation or writable workspace')
        uids.update(next_uids);workspaces.update(next_workspaces);handoffs.append(handoff)
    return tuple(handoffs)
