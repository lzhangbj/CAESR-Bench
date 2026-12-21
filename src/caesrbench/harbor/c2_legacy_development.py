"""Original D4.1/D4.2 development and authenticated case-pair continuation."""
from caesrbench.runtime.allocation_timing import allocation_timing_kwargs
from .artifact_backend import ArtifactBackend, NativeTransport, _guarded_sandbox
from .schema import ContractError, digest


class LegacyDevelopmentTransport(NativeTransport):
    def __init__(self, request, runtime, profile, *, scheduling, creation_budget, development_runtime=None):
        super().__init__(request, runtime, profile)
        self.scheduling, self.creation_budget = scheduling, creation_budget
        self.development_runtime = runtime if development_runtime is None else development_runtime

    async def allocate(self):
        from .c2_legacy_runtime import verify_dependencies
        r = self.request
        if self._allocation_check is None:
            raise ContractError('Original C2 shared allocation guard required')
        await self._allocation_check()
        base = self.development_runtime.base
        value = self.development_runtime.verify(full=False)['legacy_dependencies']
        public, scorer = verify_dependencies(value, base, r.binding.task_id)
        # Imports occur only after authenticating the adjacent original NumPy /
        # SciPy closure; original validate_receipt remains unchanged.
        from caesrbench.tasks.c2_visual.cluster import C2ClusterSandbox
        class OfflineSandbox(C2ClusterSandbox):
            def prepare_pillow_wheel(self):
                return public.prepare_pillow_wheel()

            def prepare_media_bundle(self, directory):
                return public.prepare_media_bundle(directory)

            def scoring_dependency_sources(self):
                return scorer.scoring_dependency_sources()
        p = self.profile
        if p.runtime_storage_mib != 24576 or p.memory_mib % 1024 or p.workspace_mib % 1024:
            raise ContractError('Original C2 exact GiB resources required')
        resources = dict(cpu=p.cpu_cores, ram_gib=p.memory_mib//1024, gpu=p.gpu_count,
                         storage_gib=p.workspace_mib//1024, seconds=p.command_wall_seconds, flexible_resources=True)
        role = {'development': 'development', 'execution': 'simulation', 'judge': 'scoring'}[r.invocation.stage_id]
        self.sandbox = _guarded_sandbox(OfflineSandbox, self._allocation_check,
            scheduling=self.scheduling, creation_budget=self.creation_budget)(r.directory/'backend',
            role=role, resources=resources, phase_seconds=p.command_wall_seconds, queue_seconds=r.controls.queue_seconds)
        self.sandbox.controller_cache_root = r.directory/'cache'
        return await self.sandbox.prepare_allocation(setup_seconds=r.controls.setup_seconds,
            cleanup_seconds=r.controls.cleanup_seconds, transfer_seconds=r.controls.transfer_seconds, training_pool=True, **allocation_timing_kwargs(r.controls))

    async def setup(self, projection):
        if self.request.invocation.stage_id != 'development':
            return await super().setup(projection)
        if {p.name for p in projection.iterdir()} != {'public'}:
            raise ContractError('Original C2 development must expose only public files')
        report = await self.sandbox.prepare_cluster(self.development_runtime.base.root, projection/'public',
            setup_seconds=self.request.controls.setup_seconds, training_pool=True)
        report['harbor_development'] = dict(public_only=True,
            dependency_identity=self.development_runtime.verify(full=False)['legacy_dependencies'],
            deadline_reset=False, qualification_passed=False)
        self.sandbox._record('artifact-development-readiness.json', report)
        return report


class LegacyContinuationFactory:
    def __init__(self, runtime, *, binding, profile, invocations, case_ids, launch_check, scheduling,
                 creation_ledger, capture_bytes, continuation, transport_factory=None):
        from .artifact_development_backend import ArtifactDevelopmentContinuation
        from .artifact_development_recipe import LEGACY_C2_TASKS
        from .artifact_backend import RuntimeBundle, C2_KIND
        if (binding.task_id not in LEGACY_C2_TASKS or type(runtime) is not RuntimeBundle or runtime.kind != C2_KIND
                or type(continuation) is not ArtifactDevelopmentContinuation
                or type(capture_bytes) is not int or capture_bytes <= 0):
            raise ContractError('Exact original C2 authenticated continuation required')
        continuation.verify_for(binding=binding, profile=profile, case_ids=case_ids, runtime=runtime,
            scheduling=scheduling, creation_ledger=creation_ledger, post_units=2*len(case_ids))
        self.invocations = {(i.case_key, i.stage_id): i for i in invocations}
        if (len(self.invocations) != len(invocations)
                or set(self.invocations) != {(c, s) for c in binding.case_ids for s in ('execution', 'judge')}):
            raise ContractError('Complete original twelve-case C2 mapping required')
        self.runtime, self.binding, self.profile = runtime, binding, profile
        self.case_ids, self.launch_check, self.scheduling = tuple(case_ids), launch_check, scheduling
        self.continuation, self.capture_bytes, self.transport_factory = continuation, capture_bytes, transport_factory
        from .artifact_groups import invocation_data
        self.backend_id = 'native-original-c2-development-continuation-v1:' + digest(dict(
            continuation=continuation.identity(), runtime=runtime.identity, capture_bytes=capture_bytes,
            invocations=[dict(stage_id=i.stage_id, case_id=i.case_key, **invocation_data(i)) for i in invocations],
            recording_transport=transport_factory is not None))

    def __call__(self, request):
        self.continuation.verify()
        if (request.binding != self.binding or request.profile.sha256 != self.profile.sha256
                or request.case_id not in self.case_ids
                or self.invocations.get((request.case_id, request.invocation.stage_id)) != request.invocation):
            raise ContractError('Original C2 continuation request differs from bound case/stage')
        if self.transport_factory is not None:
            transport = self.transport_factory
        else:
            from .c2_legacy_runtime import capacity
            development = self.continuation.owner.runtime
            stage = next(s for s in self.profile.stages if s.stage_id == request.invocation.stage_id)
            resources = stage.data['resources']
            inputs = sum(((item.root/name).stat().st_size+4095)//4096*4096
                         for item in request.data.inputs.values() for name in item.files)
            public = sum(((item.root/name).stat().st_size+4095)//4096*4096
                         for item in request.data.inputs.values() for name in item.files
                         if item.guest_path.startswith(('/public/', '/stage/package/public/')))
            measured = capacity(self.runtime, development.verify(full=False)['legacy_dependencies'], task=self.binding.task_id,
                input_bytes=inputs, public_bytes=public, workspace_bytes=resources['workspace_mib']*1024**2,
                runtime_bytes=resources['runtime_mib']*1024**2)
            if (measured['largest_transfer_payload_upper_bytes'] > request.controls.transfer.max_bytes
                    or measured['largest_dependency_transfer_entries'] > request.controls.transfer.max_entries):
                raise ContractError('Original C2 runtime/input exceeds admitted transfer protection')
            def transport(r, runtime, profile):
                return LegacyDevelopmentTransport(r, runtime, profile, scheduling=self.scheduling,
                    creation_budget=self.continuation.budget(), development_runtime=development)
        return LegacyContinuationBackend(request, self.runtime, self.launch_check,
            transport_factory=transport, capture_bytes=self.capture_bytes, controller_check=self.continuation.verify)


class LegacyContinuationBackend(ArtifactBackend):
    async def allocate(self):
        if self._allocation_check is None:
            raise ContractError('Original C2 continuation requires shared exact allocation guard')
        return await super().allocate()
