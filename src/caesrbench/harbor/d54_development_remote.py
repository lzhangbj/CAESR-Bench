"""Persistent support-volume original facade and conservative clock handshake.

This is the model-free protocol core, not a provider or a resource authority.
The typed remote scientific/acceptance continuation is deliberately not exposed
until its actual current-worker stop proof is wired. A caller cannot resume a
suspension or accept a submission by sending a result/boolean over this mailbox.
"""
from dataclasses import asdict
import math
import os
from pathlib import Path
import time
import uuid

from .budgets import Deadline
from .d54_development_facade import OriginalFacade,FacadeRequest
from .d54_development_mailbox import D54FacadeMailbox
from .d54_native_control import process_start
from .schema import ContractError,canonical_bytes,digest

SCHEMA='harbor-d54-support-persistent-facade-v2'


def validate_scorer_sources(value):
    if (type(value) is not dict or set(value)!={'schema','owner_source_sha256','payload_sources_sha256'}
            or value['schema']!='harbor-d54-bound-remote-scorer-sources-v1'):
        raise ContractError('Exact fixed D54 support scorer sources required')
    for key in ('owner_source_sha256','payload_sources_sha256'):
        if type(value[key]) is not str or len(value[key])!=64 or any(c not in '0123456789abcdef' for c in value[key]):
            raise ContractError('D54 original support scorer source pin malformed')
    return value


class D54RemoteFacadeSession:
    """One exact original instance, one local clock mapping, serial tool calls.

    Activation uses support t0 sampled before its challenge is delivered. The
    controller samples remaining from its *existing* deadline after receiving
    that challenge. Support end=t0+remaining subtracts handshake time instead of
    creating a new3600s budget. Controller and support monotonic numbers are
    never compared. The controller must continue enforcing its original end.
    """
    def __init__(self,facade,mailbox,*,support_work,clock=time.monotonic,projection_inputs=None,partition=None,scorer_sources=None,submission_protection=None):
        if type(facade) is not OriginalFacade or type(mailbox) is not D54FacadeMailbox:
            raise ContractError('Exact original D54 facade and one-use mailbox required')
        root=Path(support_work)
        if (not root.is_absolute() or root.resolve()!=root or any(p.is_symlink() for p in (root,*root.parents))
                or mailbox.root!=root/'control'/('facade-'+mailbox.nonce)
                or facade._roots!=(root/'development/source',root/'development/package',root/'development/work')
                or facade._deadline is not None or facade._closed or facade._pending is not None or facade._clock is not clock):
            raise ContractError('D54 persistent files must be in the declared support-work namespace')
        self.facade=facade;self.mailbox=mailbox;self.root=root;self.clock=clock
        self.deadline=None;self._deadline_end=None;self.closed=False;self.paused=False;self.pending=None;self._case_projection=None
        self._instance=(facade,mailbox,facade._session,facade._nonce,mailbox._claim,clock)
        self._process=dict(pid=os.getpid(),start=process_start(os.getpid()))
        if self._process!=mailbox.claim['worker_process']:
            raise ContractError('D54 facade must live in the claimed support process')
        self._challenge_time=None;self._challenge=None
        self._projection_inputs=None;self._partition=None;self._projection_record=None
        if projection_inputs is not None or partition is not None:
            from .d54_development_remote_projection import validate_partition
            from .d54_development_remote_inputs import validate
            validate(projection_inputs);validate_partition(partition)
            if projection_inputs['context_sha256']!=mailbox.claim['context_sha256']:
                raise ContractError('D54 facade projection context differs from its owned launch')
            self._projection_inputs=canonical_bytes(projection_inputs);self._partition=canonical_bytes(partition)
        self._scorer_sources=None
        if scorer_sources is not None:
            validate_scorer_sources(scorer_sources)
            if self._projection_inputs is None:raise ContractError('D54 science requires the exact immutable projection context')
            self._scorer_sources=canonical_bytes(scorer_sources)
        self._submission_protection=None
        if submission_protection is not None:
            from .d54_development_submission import protection
            protection(submission_protection)
            if self._scorer_sources is None:raise ContractError('D54 original submission requires the source-bound persistent context')
            self._submission_protection=canonical_bytes(submission_protection)
        self._projection_identity=(self._projection_inputs,self._partition,self._scorer_sources,self._submission_protection)
        self._ready=canonical_bytes(dict(schema=SCHEMA,
            claim_sha256=digest(mailbox.claim),worker_process=self._process,
            supported_operations=['challenge','activate','call','pause','cancel']+(['project'] if self._projection_inputs is not None else [])+(['check_output','reserve_history','publish_history','complete_case','verify_submission','resume_tools'] if scorer_sources is not None else []),
            scientific_resume_authorized=False,acceptance_authorized=False,
            controller_monotonic_shared=False,development_seconds=3600,
            **({} if self._projection_inputs is None else dict(projection_inputs_sha256=digest(projection_inputs),partition_sha256=digest(partition))),
            **({} if scorer_sources is None else dict(scorer_sources_sha256=digest(scorer_sources))),
            **({} if submission_protection is None else dict(submission_protection_sha256=digest(submission_protection)))))
        import json
        mailbox.publish('ready.json',json.loads(self._ready))

    @property
    def challenge(self):
        import json
        return None if self._challenge is None else json.loads(self._challenge)

    def verify(self,*,active=True):
        f=self.facade;m=self.mailbox
        if (self._instance!=(f,m,f._session,f._nonce,m._claim,self.clock) or f._clock is not self.clock
                or self._process!=dict(pid=os.getpid(),start=process_start(os.getpid()))
                or self.closed or m.closed or f._closed
                or (self._projection_inputs,self._partition,self._scorer_sources,self._submission_protection)!=self._projection_identity
                or m.read('claim.json')!=m.claim or canonical_bytes(m.read('ready.json'))!=self._ready
                or self._challenge is not None and m.read('challenge.json')!=self.challenge
                or f._roots!=(self.root/'development/source',self.root/'development/package',self.root/'development/work')):
            raise ContractError('D54 persistent facade instance/process/namespace changed')
        f._context()
        if active:
            if self.deadline is None or f._deadline is not self.deadline or self.deadline.end!=self._deadline_end:
                raise ContractError('D54 persistent facade has no original session clock')
            if self.clock()>=self.deadline.end:raise TimeoutError('Original D54 development session expired')

    def _issue_challenge(self,args):
        self.verify(active=False)
        if args or self._challenge is not None or self.deadline is not None:
            raise ContractError('D54 clock challenge is one-use after controller readiness')
        now=self.clock()
        if type(now) not in (int,float) or not math.isfinite(now):raise ContractError('Finite D54 support clock required')
        self._challenge_time=now
        self._challenge=canonical_bytes(dict(schema=SCHEMA,challenge_nonce=uuid.uuid4().hex,
            claim_sha256=digest(self.mailbox.claim),worker_process=self._process))
        self.mailbox.publish('challenge.json',self.challenge)
        return dict(kind='challenge',challenge=self.challenge)

    def _activate(self,args):
        self.verify(active=False)
        if (self._challenge is None or self.deadline is not None or type(args) is not dict or set(args)!={'challenge_sha256','remaining_seconds'}
                or args['challenge_sha256']!=digest(self.challenge)
                or type(args['remaining_seconds']) not in (int,float)
                or not math.isfinite(args['remaining_seconds']) or not 0<args['remaining_seconds']<=3600):
            raise ContractError('D54 activation needs one current challenge and original remaining allowance')
        now=self.clock();end=self._challenge_time+args['remaining_seconds']
        if now<self._challenge_time or now>=end:raise TimeoutError('D54 activation expired during conservative handshake')
        self.deadline=Deadline(end);self._deadline_end=end;self.facade.bind_deadline(self.deadline)
        return dict(kind='activated',worker_process=self._process,challenge_sha256=digest(self.challenge),
            remaining_seconds=end-now,remote_deadline_monotonic=end,controller_monotonic_shared=False,
            renewed=False)

    def _call(self,args):
        self.verify()
        if self.paused or self.pending is not None:raise ContractError('D54 original facade is paused or suspended')
        if set(args)!={'name','arguments'}:raise ContractError('Exact original D54 tool envelope required')
        try:
            result=self.facade.dispatch(args['name'],args['arguments'])
            if type(result) is FacadeRequest:
                snapshot=self.facade.snapshot(result) if result.kind=='run_development' else None
                self.pending=result;self.verify()
                return dict(kind='suspended',request=asdict(result),request_sha256=digest(asdict(result)),
                    snapshot=None if snapshot is None else snapshot.data,scientific_result=None,
                    same_original_instance=True,resource_release_confirmed=False)
            self.verify();canonical_bytes(result)
            return dict(kind='tool_result',value=result)
        except ContractError:raise
        except ValueError as exc:
            # Only an original repairable validation error. Identity/protocol
            # ContractError subclasses ValueError and must never enter this path.
            self.verify()
            return dict(kind='tool_error',error_type=type(exc).__name__,error=str(exc),repairable=True)

    def handle_next(self):
        """The owner calls this serially; duplicate effects are never replayed."""
        try:
            message=self.mailbox.consume()
            op=message['operation'];args=message['arguments']
            if op=='challenge':result=self._issue_challenge(args)
            elif op=='activate':result=self._activate(args)
            elif op=='call':result=self._call(args)
            elif op=='project':
                self.verify()
                from .d54_development_remote_projection import stage_current_case,relocate_current_case,validate_partition
                import json
                if (self._projection_inputs is None or self.pending is None or set(args)!={'request_sha256'}
                        or args['request_sha256']!=digest(asdict(self.pending)) or self._projection_record is not None):
                    raise ContractError('D54 projection needs the same owned original suspended call')
                value=json.loads(self._projection_inputs);capacity=validate_partition(json.loads(self._partition))
                record=stage_current_case(self,value,**capacity)
                relocated=relocate_current_case(self,value,record)
                self._projection_record=canonical_bytes(dict(record=record,relocation=relocated))
                result=dict(kind='projected',**json.loads(self._projection_record))
            elif op=='check_output':
                self.verify()
                if (self._scorer_sources is None or self.pending is None or set(args)!={'request_sha256'}
                        or args['request_sha256']!=digest(asdict(self.pending))):
                    raise ContractError('D54 output check requires the current original scientific request')
                from .d54_development_remote_validation import check_output
                import json
                result=check_output(self,json.loads(self._projection_inputs))
            elif op in ('reserve_history','publish_history','complete_case'):
                self.verify()
                if self._scorer_sources is None or self.pending is None:
                    raise ContractError('D54 history/science continuation has no exact current source-bound launch')
                import json
                inputs=json.loads(self._projection_inputs);partition=json.loads(self._partition)
                if op=='complete_case':
                    if set(args)!={'retired'}:raise ContractError('Exact current D54 retired roles required')
                    from .d54_development_remote_finish import complete_case
                    result=complete_case(self,inputs,**args)
                else:
                    from .d54_development_history import reserve_archive,publish_archive
                    keys={'pair','issued','receipts','archive','archive_scope'} if op=='reserve_history' else {'reservation_sha256','relay_receipt','log_capture'}
                    if set(args)!=keys:raise ContractError('Exact current D54 history envelope required')
                    result=(reserve_archive if op=='reserve_history' else publish_archive)(self,inputs,partition,**args)
            elif op=='pause':
                self.verify()
                if args or self.paused or self.pending is not None:raise ContractError('D54 pause requires idle original tools')
                if self._submission_protection is not None:
                    from .d54_development_submission import pause
                    import json
                    result=dict(kind='paused',snapshot=pause(self,json.loads(self._projection_inputs),json.loads(self._partition)))
                else:
                    self.facade.freeze();self.paused=True
                    result=dict(kind='paused',submission=str(self.facade.submission),accepted=False,
                        resource_release_confirmed=False,worker_process=self._process)
            elif op in ('verify_submission','resume_tools'):
                self.verify()
                if self._submission_protection is None or set(args)!={'snapshot_sha256'}:
                    raise ContractError('D54 paused original submission operation differs')
                from .d54_development_submission import verify_paused,resume
                import json
                result=(verify_paused if op=='verify_submission' else resume)(self,json.loads(self._projection_inputs),json.loads(self._partition),**args)
            elif op=='cancel':
                if args:raise ContractError('D54 cancellation accepts no extra authority')
                self.verify(active=False);self.facade.cancel();self.closed=True
                result=dict(kind='cancel_requested',process_stop_confirmed=False,resource_release_confirmed=False)
            else:raise ContractError('D54 remote operation is not an authenticated continuation')
            response=self.mailbox.respond(result)
            if op=='cancel':self.mailbox.close('cancelled')
            return response
        except BaseException as exc:
            self.facade.cancel();self.closed=True
            if not self.mailbox.closed:self.mailbox.close('expired' if isinstance(exc,TimeoutError) else 'failed')
            raise
