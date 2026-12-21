"""Native harness tools backed by one already-issued C3 session clock."""
from __future__ import annotations

import asyncio
import base64
import math
import tempfile
from pathlib import Path

from .tool_feedback import command_feedback
from .tool_errors import RecoverableToolError, record_failure, tool_call
from .c3_session import C3Session
from .schema import ContractError,canonical_bytes,digest


class C3ClockView:
    """Compatibility view for existing harnesses; owns no separate deadline."""
    def __init__(self,session):self._session=session
    @property
    def deadline(self):return self._session.active_clock.deadline


class C3AgentController:
    def __init__(self,job,session,root):
        from .c3_agent_job import NativeC3AgentJob
        from .c3_agent_backend import NativeC3AgentBackend
        if (type(job) is not NativeC3AgentJob or type(session) is not C3Session
                or type(session.backend) is not NativeC3AgentBackend or session.backend.job is not job
                or session.request!=job.request or session.state!='active'):
            raise ContractError('Exact active owned native C3 agent session required')
        self.job=job;self.c3_session=session;self.backend=session.backend;self.root=Path(root)
        self.session=C3ClockView(session);self.c3_mode=session.request.mode
        self._clock=session.active_clock;self._wire=digest(self._clock.wire)
        self._request=session.request.sha256;self._job=digest(job.identity())
        self.state='active';self.accepted_event=asyncio.Event();self.lock=asyncio.Lock()
        self.frozen=None;self.finish_provenance=None;self.events=[];self.failure=None
        self.verify_scope()

    def verify_scope(self):
        if (self.c3_mode not in ('online','development') or self.c3_session.active_clock is not self._clock
                or digest(self._clock.wire)!=self._wire or self._clock.deadline.end-self._clock.started!=3600
                or self.c3_session.request.sha256!=self._request or self.job.request.sha256!=self._request
                or self._clock.request_sha256!=self._request or digest(self.job.identity())!=self._job
                or self.session.deadline is not self._clock.deadline):
            raise ContractError('Native C3 agent request, runtime, harness or original clock changed')

    def remaining(self):
        return self.c3_session.remaining()

    def notices(self):
        return self.c3_session.time_context()['notices']

    def initial_notices(self):
        self.verify_scope()
        return ['Development deadline UTC Unix: '+str(self._clock.expires_unix),*self.notices()]

    def _active(self):
        self.verify_scope()
        if self.state!='active' or self.failure is not None or self.c3_session.state!='active':
            raise ContractError('Native C3 agent tools are closed')
        if self.remaining()<=0:raise TimeoutError('Original C3 agent deadline expired')

    @staticmethod
    def _text(value):return [dict(type='text',text=canonical_bytes(value).decode())]

    @tool_call
    async def call(self,name,arguments):
        from .c3_agent_tools import native_tools
        # The exact scope is checked once after acquiring the operation lock.
        # Schema selection itself cannot authorize an operation.
        schemas={row['name']:row['inputSchema'] for row in native_tools(mode=self.c3_mode)}
        if not isinstance(arguments,dict) or type(name) is not str or name not in schemas or set(arguments)!=set(schemas[name]['properties']):
            raise RecoverableToolError('invalid_arguments')
        if name=='get_time':
            self._active()
            return self._text(self.c3_session.get_time())+[dict(type='text',text=n) for n in self.notices()]
        async with self.lock:
            self._active()
            try:
                async with asyncio.timeout(self.remaining()):
                    if name=='exec':
                        argv=arguments['argv'];seconds=arguments['seconds']
                        if (not isinstance(argv,list) or not argv or any(not isinstance(x,str) or not x or '\0' in x for x in argv)
                                or sum(map(len,argv))>65536 or type(seconds) not in (int,float) or not math.isfinite(seconds) or seconds<=0):
                            raise RecoverableToolError('invalid_command')
                        result=await self.c3_session.execute(argv,min(seconds,self.remaining()))
                        if result.get('cleanup_confirmed') is not True:
                            raise ContractError('Guest command writers did not stop')
                        self._active();content=self._text(command_feedback(result))
                    elif name=='read_image':
                        path=arguments['path']
                        if (not isinstance(path,str) or not path.startswith(('/public/','/work/'))
                                or '..' in Path(path).parts or '\0' in path):
                            raise RecoverableToolError('invalid_image_path')
                        from caesrbench.perception.png import MAX_IMAGE_BYTES,decode_rgb_png
                        data=await self.backend.read_image(path,MAX_IMAGE_BYTES,self.remaining())
                        if not isinstance(data,bytes) or len(data)>MAX_IMAGE_BYTES:raise ContractError('Image transfer bound exceeded')
                        try:decode_rgb_png(bytes(data))
                        except ValueError as exc:raise RecoverableToolError('unsupported_image') from exc
                        self._active()
                        from .image_preview import image_content
                        content=image_content(data)
                    else:content=await self._submit()
                self.events.append(dict(tool=name,status='returned'))
                return content+[dict(type='text',text=n) for n in self.notices()]
            except RecoverableToolError:
                raise
            except BaseException as exc:
                record_failure(self,exc);self.state='failed';raise

    async def _submit(self):
        if self.c3_mode=='online':
            provenance=await self.backend.finish_live(self.remaining())
            self.verify_scope()
            if (self.state!='active' or self.failure is not None
                    or self.c3_session.state not in ('active','terminal')):
                raise ContractError('Native online completion is no longer owned')
            if self.remaining()<=0:raise TimeoutError('Original C3 deadline expired during finish')
            provenance.verify(self.c3_session)
            self.finish_provenance=provenance;self.state='finished'
            self.accepted_event.set()  # Harness protocol completion, never artifact acceptance.
            return self._text(dict(accepted=True,online_finished=True,artifact_accepted=False,
                terminal=provenance.data))
        from .c3_modes import prepare_submission
        from .lifecycle import CandidateSubmissionError
        self.root.mkdir(parents=True,exist_ok=True)
        # This private directory is outside every guest mount. Failed candidates
        # and provisional receipts are removed before tools become available.
        try:
            with tempfile.TemporaryDirectory(prefix='.submission-',dir=self.root) as temporary:
                source=Path(temporary)/'snapshot'
                await self.backend.collect_candidate(source,self.job.controls.transfer,self.remaining())
                self._active()
                prepared=prepare_submission(self.c3_session,self.job.adapter(),source=source,
                    destination=Path(temporary)/'freeze')
                self._active()
                stopped=await self.backend.stop_writers(self.remaining())
                if stopped is not True:raise ContractError('Native development writer quiescence unknown')
                self._active()
                self.state='freezing'
                frozen=prepared.publish(self.root/'freeze',writers_stopped=self.backend.writers_stopped)
                self.verify_scope()
                frozen.verify(self.job.request)
                self.frozen=frozen;self.state='frozen';self.accepted_event.set()
        except CandidateSubmissionError as exc:
            # Recovery is possible only before irreversible writer shutdown and
            # after successful private-directory cleanup. Unknown cleanup fails.
            self._active()
            self.backend.verify_candidate_writers()
            self.events.append(dict(tool='submit',status='rejected'))
            raise RecoverableToolError('submission_rejected',
                candidate_reasons=getattr(exc,'candidate_reasons',())) from exc
        return self._text(dict(accepted=True,artifact_accepted=True,receipt_sha256=frozen.accepted.receipt_sha256,
            native_freeze_sha256=frozen.native_receipt.sha256))

    def receipt(self):
        return dict(schema='harbor-c3-agent-controller-v1',request_sha256=self._request,
            clock=self._clock.wire,state=self.state,failure_type=self.failure,
            first_failure=getattr(self,'first_failure',None),events=self.events,
            artifact_accepted=self.frozen is not None,protocol_completed=self.accepted_event.is_set(),
            terminal=None if self.finish_provenance is None else self.finish_provenance.data,
            accepted_receipt_sha256=self.frozen.accepted.receipt_sha256 if self.frozen else None)
