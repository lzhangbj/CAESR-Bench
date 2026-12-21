"""Exact D54 restricted-facade controller interface for native/hosted harnesses.

The harness-facing API is stable. Construction requires the exact
D54DevelopmentBackend to verify the current job and original tool contract. This module never substitutes a shell backend or a local scientific runner.
"""
import asyncio
import inspect
import math
from .tool_errors import RecoverableToolError, record_failure, tool_call
from datetime import datetime,timezone
from dataclasses import dataclass
from pathlib import Path
import time

from .development_run import DevelopmentController,RejectedSubmission
from .d54_native_tools import ORIGINAL_NAMES,identity as tool_identity,validate_call


_ENTRY_SEAL=object()


@dataclass(frozen=True)
class _RunEntryClock:
    controller: object
    clock: object
    wall_clock: object
    started: float
    utc: float
    task: object
    seconds: int
    seal: object
    used: bool=False


def mark_run_entry(controller):
    """Called by the trusted Harbor run method, before its first validation.

    No agent/config timestamp is accepted. A repeated entry cannot renew the
    deadline, including when validation failed before a session was created.
    """
    from .d54_shell_controller import D54ShellDevelopmentController
    if (type(controller) not in (D54DevelopmentController,D54ShellDevelopmentController)
            or controller.session is not None or controller.state!='prepared'
            or hasattr(controller,'_run_entry_clock')):
        raise ContractError('D54 run-entry clock is one-use and precedes activation')
    controller._run_entry_clock=_RunEntryClock(controller,controller.clock,controller.wall_clock,
        controller.clock(),controller.wall_clock(),asyncio.current_task(),getattr(controller.job,'development_seconds',3600),_ENTRY_SEAL)


def _entry_budget(anchor,binding,profile,clock,wall_clock):
    """Consume the same-process entry clock once; no alternate deadline input."""
    from caesrbench.runtime.agent_time import AgentTimeBudget
    if (type(anchor) is not _RunEntryClock or anchor.seal is not _ENTRY_SEAL or anchor.used
            or anchor.task is not asyncio.current_task()
            or anchor.clock is not clock or anchor.wall_clock is not wall_clock
            or anchor.seconds!=getattr(anchor.controller.job,'development_seconds',3600)
            or anchor.controller.job.binding is not binding or anchor.controller.job.profile is not profile
            or getattr(anchor.controller,'_run_entry_clock',None) is not anchor
            or any(type(v) not in (int,float) or not math.isfinite(v) for v in (anchor.started,anchor.utc))):
        raise ContractError('D54 run-entry clock changed owner or identity')
    seconds=anchor.seconds
    now=clock()
    if not anchor.started<=now<anchor.started+seconds:
        raise TimeoutError('D54 run-entry activity deadline expired or clock moved backwards')
    object.__setattr__(anchor,'used',True)
    budget=AgentTimeBudget(seconds,deadline=anchor.started+seconds,clock=clock)
    return budget,dict(development_seconds=seconds,deadline_monotonic=budget.deadline,
        deadline_utc=datetime.fromtimestamp(anchor.utc+seconds,timezone.utc).isoformat(),
        clock_origin='trusted_harbor_agent_run_entry',started_monotonic=anchor.started)
from .lifecycle import CandidateSubmissionError
from .schema import ContractError,canonical_bytes


class D54DevelopmentController(DevelopmentController):
    """Original12 facade tools plus shared get_time and explicit submit.

    Backend contract (all resource actions stay task owned):
      verify_controller(job) / bind_development_clock(session): synchronous None
      facade_call(name,arguments,seconds): async original tool result envelope
      stop_writers / collect_submission / resume_writers / close: original
        stopped-snapshot lifecycle, authenticated by this exact backend
      bind_accepted(accepted): synchronous None, current paused snapshot only
    """
    def __init__(self,job,backend,root,*,clock=time.monotonic,wall_clock=time.time):
        if type(self) is not D54DevelopmentController:raise ContractError('Exact D54 facade controller required')
        self.job=job;self.backend=backend
        self._exact_backend()
        super().__init__(job,backend,root,clock=clock,wall_clock=wall_clock)

    @staticmethod
    def _sync_none(result):
        if result is not None:
            if inspect.iscoroutine(result):result.close()
            raise ContractError('D54 controller guard must complete synchronously without alternate authorization')

    def _exact_backend(self):
        try:from .d54_development_backend import D54DevelopmentBackend
        except ModuleNotFoundError as exc:
            if exc.name!='caesrbench.harbor.d54_development_backend':raise
            raise ContractError('D54 genuine development backend is not yet wired; facade production route is closed') from exc
        if type(self.backend) is not D54DevelopmentBackend:
            raise ContractError('D54 facade cannot use a generic shell or substituted backend')
        self._sync_none(self.backend.verify_controller(self.job))

    def tool_contract(self):
        if type(self) is not D54DevelopmentController:raise ContractError('Exact D54 tool-contract selector required')
        return tool_identity()

    def activate(self,allocation):
        self._exact_backend()
        initial=super().activate(allocation,_clock_anchor=getattr(self,'_run_entry_clock',None))
        self._sync_none(self.backend.bind_development_clock(self.session))
        return initial

    async def prepare_harness(self):
        """Bind the remote clock before any provider can spend model time."""
        self._exact_backend();self._active()
        from .d54_development_remote_client import D54RemoteFacadeClient
        backend=self.backend
        if (backend.state!='active' or backend._session is not self.session
                or type(backend.client) is not D54RemoteFacadeClient):
            raise ContractError('D54 harness requires its current active facade/session')
        await backend.client.activate()
        self._active()

    @tool_call
    async def call(self,name,arguments):
        self._exact_backend();validate_call(name,arguments);self._active()
        if name=='get_time':return self._text(self.session.get_time())+[dict(type='text',text=n) for n in self.notices()]
        async with self.lock:
            self._active()
            try:
                async with asyncio.timeout(self.remaining()):
                    if name=='submit':content=await self._submit()
                    elif name in ORIGINAL_NAMES:
                        value=await self.backend.facade_call(name,dict(arguments),self.remaining())
                        self._active();canonical_bytes(value)
                        if type(value) is not dict or value.get('kind') not in ('tool_result','tool_error'):
                            raise ContractError('D54 backend did not resolve the original current facade call')
                        if value['kind']=='tool_result':
                            if set(value)!={'kind','value'}:raise ContractError('D54 original tool result envelope changed')
                            content=self._text(value['value'])
                        else:
                            if (set(value)!={'kind','error_type','error','repairable'} or value['repairable'] is not True
                                    or value['error_type'] not in ('ValueError','SyntaxError') or type(value['error']) is not str):
                                raise ContractError('D54 original repairable tool error envelope changed')
                            content=self._text(dict(error=value['error'],error_type=value['error_type'],repairable=True))
                    else:raise ContractError('D54 exposes only the original facade tools')
                notices=self.notices();self.events.append(dict(tool=name,status='returned',notices=notices))
                return content+[dict(type='text',text=n) for n in notices]
            except (RejectedSubmission,CandidateSubmissionError):
                if name!='submit' or self.state!='submitting':
                    self.failure='candidate_rejection_outside_stopped_submission';raise
                try:
                    self._exact_backend()
                    if self.remaining()<=0:raise TimeoutError('Original D54 development deadline expired')
                    async with asyncio.timeout(self.remaining()):resumed=await self.backend.resume_writers(self.remaining())
                    if resumed is not True or self.remaining()<=0:raise ContractError('D54 original facade resumption unconfirmed')
                except BaseException:
                    self.failure='submission_writer_recovery_failed';raise
                self.state='active';self.events.append(dict(tool=name,status='candidate_rejected'))
                return self._text(dict(accepted=False,reason='Task validator rejected submission; repair within the unchanged deadline.'))
            except RecoverableToolError:
                raise
            except BaseException as exc:
                record_failure(self,exc);raise

    async def _submit(self):
        self._exact_backend()
        if await self.backend.stop_writers(self.remaining()) is not True:raise ContractError('D54 facade and case writers are not quiescent')
        self.state='submitting';snapshot=self.root/('submission-'+str(len(self.events)))
        if snapshot.exists() or snapshot.is_symlink():raise ContractError('D54 submission destination already occupied')
        def validate(path):
            from .adapters import ValidationResult
            value=self.job.validator(path)
            if type(value) is not ValidationResult:raise ContractError('D54 original validator returned no exact ValidationResult')
            if not value.valid:raise RejectedSubmission('Task rejected snapshot')
            return value
        try:
            await self.backend.collect_submission(snapshot,self.job.controls.transfer,self.remaining())
            accepted=self.session.submit(snapshot,self.root/'accepted',writer_quiescence=lambda:True,
                validator=validate,max_bytes=self.job.max_bytes,max_entries=self.job.max_entries,protection=self.job.controls.transfer)
        except (RejectedSubmission,CandidateSubmissionError) as exc:
            self._discard_rejected_snapshot(snapshot,exc);raise
        self._sync_none(self.backend.bind_accepted(accepted))
        self._active_after_acceptance()
        self.state='accepted';self.accepted_event.set()
        return self._text(dict(accepted=True,receipt_sha256=accepted.receipt_sha256))

    def _active_after_acceptance(self):
        if self.remaining()<=0:raise TimeoutError('D54 acceptance binding finished after original deadline')
        if self.failure is not None:raise ContractError('D54 controller failed while binding acceptance')
