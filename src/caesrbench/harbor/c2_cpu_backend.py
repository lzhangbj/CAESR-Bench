"""Exact D6.2/D6.5 native preallocation lifecycle; task factories stay strict."""
import asyncio
from dataclasses import replace

from .artifact_backend import _plain
from .c2_ordinary_backend import OrdinaryBackend
from .c2_ordinary_projection import project
from .c2_cpu_transport import CPUTransport,projection_capacity,registered_runtime
from .schema import ContractError,canonical_bytes


def cpu_stage_profile(stage):
    from .c1_native_runtime import stage_profile
    return replace(stage_profile(stage),guest_shm_mib=0,cuda_cache_mib=0,
                   guest_processes=128 if stage.stage_id=='execution' else 256)


class CPUArtifactBackend(OrdinaryBackend):
    def __init__(self,request,factory):
        registered_runtime(factory.runtime,request.binding.task_id,request.profile.sha256)
        self.factory=factory;self.request=request;self.runtime=factory.runtime;self.launch_check=factory.launch_check
        self.transport_factory=factory.transport_factory;self.transport=None;self.outcome=None;self._allocation_check=None
        self.controller_check=factory.verify_controller;self.directory=_plain(request.directory)
        self.stage=next(s for s in request.profile.stages if s.stage_id==request.invocation.stage_id)
        self.profile=cpu_stage_profile(self.stage)
        if request.data is None or dict(request.resource_request)!=self.stage.resource_request():
            raise ContractError('Exact resolved CPU family data/resources required')
        self.capture_bytes=None;self.transfer_bytes=request.controls.transfer.max_bytes
        self.capacity=None;self.projection=None
        self._verify()

    async def allocate(self):
        if self.transport is not None:raise ContractError('No CPU family allocation retry')
        self._verify();await asyncio.to_thread(self.runtime.verify);await self._authorize()
        self.directory.mkdir(parents=True,exist_ok=False)
        self.projection=await asyncio.to_thread(project,self.request.data,self.directory/'projection')
        root,mounts,files=self.projection
        self.capacity=projection_capacity(self.runtime,root,self.profile,self.stage.stage_id)
        (self.directory/'projection.json').write_bytes(canonical_bytes(dict(
            data_sha256=self.request.data.sha256,mounts=mounts,files=files,capacity=self.capacity))+b'\n')
        if self.transport_factory is None:
            self.transport=CPUTransport(self.request,self.runtime,self.profile,
                scheduling=self.factory.scheduling,creation_budget=self.factory.budget())
            self.transport.prepare_inputs(root,mounts)
        else:self.transport=self.transport_factory(self.request,self.runtime,self.profile)
        if hasattr(self.transport,'set_allocation_check'):self.transport.set_allocation_check(self._authorize)
        return await self.transport.allocate()

    async def setup(self):
        if self.transport is None or self.projection is None:raise ContractError('CPU family setup before measured allocation')
        self._verify();result=await self.transport.setup(*self.projection);self._verify();return result
