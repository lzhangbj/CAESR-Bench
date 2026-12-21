"""Exact native development backend for the separately admitted C3 agent Job."""
from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass
import json
from pathlib import Path
import tempfile
import time

from .c3_native_backend import NativeC3Backend
from .schema import ContractError,canonical_bytes,digest


@dataclass(frozen=True)
class NativeOnlineFinish:
    _json: str
    @property
    def data(self):return json.loads(self._json)
    def verify(self,session):
        backend=session.backend
        if (type(backend) is not NativeC3AgentBackend or session.request.mode!='online'
                or backend.finish_provenance is not self or not backend.writers_stopped()
                or self.data!=dict(schema='harbor-c3-native-online-finish-v1',artifact_accepted=False,
                    request_sha256=session.request.sha256,session_id=session.session_id,
                    context_sha256=session.request.context.sha256,simulator_uid=backend.pair.resources[1].uid,
                    terminal_sha256=digest(backend.terminal_report))):
            raise ContractError('Online finish lacks exact native terminal provenance')
        return self.data


class NativeC3AgentBackend(NativeC3Backend):
    """Shares native setup/activation/cleanup; admits no final candidate code."""
    def __init__(self,job,*,launch_check,creation_budget):
        from .c3_agent_job import NativeC3AgentJob
        from .scheduling import PodCreationBudget
        if (type(job) is not NativeC3AgentJob or type(creation_budget) is not PodCreationBudget
                or creation_budget.scope!=job.scheduling or creation_budget.claims or not callable(launch_check)):
            raise ContractError('Exact original C3 agent Job and fresh outer ledger required')
        job.identity();self.job=job;self.request=job.request;self.backend_id=job.backend_id
        self.factory=self;self.runtime=job.runtime;self.frozen=None
        self.scheduling=job.scheduling;self.creation_budget=creation_budget;self.launch_check=launch_check
        self.owner=None;self.pair=None;self.services=None;self.cleanup=None;self.reports={};self.last_complete_action=None
        self.queue_left=job.controls.queue_seconds;self.command_active=False;self.last_command=None
        self.quiescence=None;self.finish_provenance=None

    def verify(self):self.job.identity()

    def bind_session(self,session,admission):
        from .c3_agent_job import NativeC3AgentAdmission
        if (self.owner is not None or type(admission) is not NativeC3AgentAdmission
                or admission.data!=NativeC3AgentAdmission(self.job).data):
            raise ContractError('Exact single native agent session admission required')
        self.owner=session;self.directory=session.directory/'native'

    async def allocate(self,request,session_id):
        from .c3_pair_transport import (D71PairAllocation,D81PairAllocation,D91PairAllocation,
            VariantOnlineAllocation,VariantDevelopmentAllocation)
        from .c3_runtime_variants import NativeVariantRuntime
        if request!=self.request or session_id!=self.owner.session_id or self.pair is not None:
            raise ContractError('Native agent allocation identity/reuse refused')
        cls=(VariantOnlineAllocation if request.mode=='online' else VariantDevelopmentAllocation) if type(self.runtime) is NativeVariantRuntime else {
            'D7.1':D71PairAllocation,'D8.1':D81PairAllocation,'D9.1':D91PairAllocation}[request.binding.task_id]
        self.pair=cls(request,self.directory,runtime=self.runtime,launch_check=self._guard,
            scheduling=self.scheduling,creation_budget=self.creation_budget)
        if request.controls.pod_create_seconds is None:
            self.pair.queue_allowance=self.queue_left
        await self.pair.allocate()
        if request.controls.pod_create_seconds is None:
            self.queue_left-=self.pair.queue_elapsed
        return await self.pair.snapshot_scheduled_resources()

    async def execute(self,argv,seconds):
        if self.quiescence is not None or self.command_active:raise ContractError('Native agent writers are closed or busy')
        self.command_active=True
        # Cancellation or transport failure is not evidence that guest children
        # stopped. Preserve unknown cleanup until an actual result attests it.
        self.last_command=dict(cleanup_confirmed=False)
        try:
            result=await self.services.agent.execute(list(argv),min(seconds,self.owner.remaining()))
            from .tool_errors import check_command_result
            check_command_result(result)
            self.last_command=dict(exit_code=result.get('exit_code'),cleanup_confirmed=True)
            return result
        finally:self.command_active=False

    async def read_image(self,path,max_bytes,seconds):
        from .image_preview import IMAGE_READER, parse_image_result
        result=await self.execute(('python3','-c',IMAGE_READER,path,str(max_bytes)),seconds)
        return parse_image_result(result)

    async def stop_writers(self,seconds):
        if self.quiescence is not None:return self.writers_stopped()
        if seconds<=0 or self.command_active:raise ContractError('No time or guest command quiescence')
        from .c3_pair_run import STOP
        proxy=self.services.processes['proxy']
        stopped=json.loads(await self.services.agent.trusted_exec(
            ['/usr/bin/python3','-c',STOP,json.dumps(proxy)],timeout=min(12,seconds)))
        self.quiescence=dict(command_active=False,last_command=self.last_command,proxy=dict(proxy),stopped=stopped)
        if not self.writers_stopped():raise ContractError('Native writer/proxy cleanup unconfirmed')
        self.services.agent.c3_required_service_pid=None
        from .c3_session import _write
        _write(self.directory/'writer-quiescence.json',self.quiescence)
        return True

    def writers_stopped(self):
        q=self.quiescence
        return (q is not None and not self.command_active and q['command_active'] is False
            and (q['last_command'] is None or q['last_command'].get('cleanup_confirmed') is True)
            and q['stopped'].get('stopped') is True
            and all(q['stopped'].get(k)==q['proxy'][k] for k in ('pid','start')))

    async def finish_live(self,seconds,*,reason='finish'):
        if self.request.mode!='online':raise ContractError('Live finish requires an online episode')
        if self.finish_provenance is not None:
            self.finish_provenance.verify(self.owner);return self.finish_provenance
        await self.stop_writers(seconds)
        result=await self.services.control(dict(op='__terminate',reason=reason,session_id=self.owner.session_id,
            protocol_version=self.request.context.contract.protocol_version,contract_sha256=self.request.context.contract.digest),seconds=seconds)
        terminal=result.get('terminal')
        if (result.get('ok') is not True or not isinstance(terminal,dict)
                or type(terminal.get('control_ticks')) is not int or terminal['control_ticks']<0
                or terminal.get('task_id')!=self.request.binding.task_id
                or terminal.get('profile')!=self.request.profile.data['profile']):
            raise ContractError('Native online terminal identity unavailable')
        self.terminal_report=terminal;self.last_complete_action=terminal['control_ticks'] or None
        self.finish_provenance=NativeOnlineFinish(canonical_bytes(dict(schema='harbor-c3-native-online-finish-v1',
            artifact_accepted=False,request_sha256=self.request.sha256,session_id=self.owner.session_id,
            context_sha256=self.request.context.sha256,simulator_uid=self.pair.resources[1].uid,
            terminal_sha256=digest(terminal))).decode())
        self.finish_provenance.verify(self.owner);return self.finish_provenance

    async def finalize(self,reason):
        await self.finish_live(self.request.controls.transfer_seconds,reason=reason)
        return dict(session_id=self.owner.session_id,context_sha256=self.request.context.sha256,
            terminal=True,writers_stopped=True,reason=self.terminal_report.get('termination_reason'),
            last_complete_action=self.last_complete_action)

    async def collect_submission(self,destination,protection,seconds):
        if not self.writers_stopped():raise ContractError('Only stopped native writers may be snapshotted')
        from .c3_agent_transfer import collect_submission
        async with asyncio.timeout(min(seconds,self.request.controls.transfer_seconds)):
            return await collect_submission(self.services.agent,Path(destination),protection)

    def verify_candidate_writers(self):
        """Guest commands have ended; the trusted proxy is intentionally live."""
        if (self.quiescence is not None or self.command_active
                or self.last_command is not None and self.last_command.get('cleanup_confirmed') is not True
                or self.owner.state != 'active'
                or self.services.agent.closed or not self.services.agent.clean
                or getattr(self.services.agent,'_artifact_frozen',False)):
            raise ContractError('Native candidate writer/transport state is not repairable')

    async def collect_candidate(self,destination,protection,seconds):
        self.verify_candidate_writers()
        from .c3_agent_transfer import collect_submission
        async with asyncio.timeout(min(seconds,self.request.controls.transfer_seconds)):
            result=await collect_submission(self.services.agent,Path(destination),protection,freeze=False)
        self.verify_candidate_writers()
        return result
