"""Typed native artifact development and authenticated post-submit continuation.

Legacy D21DevelopmentFactory and its schemas are unchanged. This extension
reuses its serialized command/snapshot/repair state machine and binds one shared
creation ledger across the development lease and original post-submit stages.
"""
import asyncio
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

from .artifact_backend import _plain, controller_code_identity
from .artifact_development_recipe import ArtifactDevelopmentRecipe, C1_TASKS, LEGACY_C2_TASKS, CPU_TASKS, D5_TASKS, cpu_runtime_class, project_public
from .artifact_development_runtime import ArtifactDevelopmentRuntime
from .development_backend import D21DevelopmentBackend
from .schema import ContractError, canonical_bytes, digest
from .scheduling import PodCreationBudget, SchedulingScope


def _legacy_profile(profile):
    from .c2_ordinary_resources import resource_revision
    return resource_revision(profile) is None


def d43_case_profile(profile):
    if profile.task_id != 'D4.3':return False
    from .c2_ordinary_runtime import selected_profile
    from .tasks.d4_case_config import VERSION
    return profile.sha256 == selected_profile('D4.3', revision=VERSION).sha256


def continuation_case_slots(profile):
    """Select new case concurrency only for an exact versioned profile.

    Historical D4/D6 profiles retain their single-slot continuation. A topology
    field alone cannot silently change the admitted execution conditions.
    """
    task = profile.task_id
    if task in D5_TASKS:
        return profile.data['topology']['case_chain_slots']
    if task.startswith('D4.'):
        from .registry import load_profiles
        from .tasks.d4_case_config import VERSION, case_profile
        if profile.data.get('topology', {}).get('schema') == VERSION:
            if profile.sha256 != case_profile(load_profiles(revision='round2')[task]).sha256:
                raise ContractError('Exact D4 two-chain continuation profile required')
            return 2
    if task.startswith('D6.'):
        from .tasks.d6_resources import REVISION, selected_profile
        if profile.data.get('execution_resource_revision') == REVISION:
            if profile.sha256 != selected_profile(task).sha256:
                raise ContractError('Exact D6 resource continuation profile required')
            return 2 if task == 'D6.1' else 1
    return 1


def installed_adapter(binding, profile, root, source_evidence):
    task = binding.task_id
    if task.startswith('D1.'):
        from .tasks.d1_adapter import D1Adapter
        return D1Adapter((binding,), source_evidence=source_evidence)
    if task.startswith('D2.'):
        from .tasks.d2_artifact import D2ArtifactAdapter
        return D2ArtifactAdapter(root, (binding,), profiles={task: profile})
    if task.startswith('D3.'):
        from .c1_native import d3_paths
        from .tasks.d3_adapter import D3ArtifactAdapter
        from .tasks.d3_artifact import PreparedD3
        return D3ArtifactAdapter(PreparedD3(root, binding, profile), guest_paths=d3_paths(task))
    from .c2_ordinary_native import installed_adapter as ordinary
    return ordinary(root, binding, profile)[0]


class ArtifactDevelopmentFactory:
    def __init__(self, *, binding, profile, package_root, controls, runtime, post_runtime,
                 directory, launch_check, case_ids, public_prefix, scheduling,
                 creation_ledger, authorization, source_evidence=None,
                 transport_factory=None, post_transport_factory=None):
        if type(runtime) is not ArtifactDevelopmentRuntime or not callable(launch_check):
            raise ContractError('Typed development runtime and independent launch gate required')
        if (transport_factory is None) != (post_transport_factory is None):
            raise ContractError('Recording development must also use recording continuation transports')
        self.binding, self.profile = binding, profile
        self.package_root, self.directory = _plain(package_root), _plain(directory)
        self.controls, self.runtime, self.post_runtime = controls, runtime, post_runtime
        if binding.task_id.startswith('D1.'):
            from .c1_controller_capacity import require_d1_parser_capacity
            require_d1_parser_capacity(binding, profile, controls)
        self.launch_check = launch_check
        self.case_ids = tuple(case_ids)
        self.public_prefix, self.scheduling = public_prefix, scheduling
        self.creation_ledger = _plain(creation_ledger)
        self.authorization = dict(authorization)
        self.source_evidence = source_evidence
        self.transport_factory, self.post_transport_factory = transport_factory, post_transport_factory
        self.recording = transport_factory is not None
        self.recipe = self._recipe()
        self.stage = next(s for s in profile.stages if s.stage_id == 'development')
        from .c1_native_runtime import stage_profile
        from .c2_ordinary_runtime import execution_profile
        self.execution_profile = (stage_profile(self.stage) if binding.task_id in C1_TASKS
                                  else execution_profile(self.stage, binding.task_id))
        if binding.task_id in CPU_TASKS:
            from .c2_cpu_backend import cpu_stage_profile as cpu_profile
            self.execution_profile=cpu_profile(self.stage)
        if binding.task_id in D5_TASKS:
            from .d5_development import context_for
            self.d5_context = context_for(runtime, binding.task_id)
            self.adapter = self.d5_context.adapter(binding, profile, self.package_root)
        else:
            self.adapter = installed_adapter(binding, profile, self.package_root, source_evidence)
        self.code_sha = None if self.recording else digest(controller_code_identity())
        self._identity = self.identity()
        self.backend_id = 'native-artifact-development-v1:' + digest(self._identity)
        self.created = False
        self.backend = None
        self.creation_budget = None
        self._release = None
        self._accepted_receipt_sha = None
        self._continuation = None
        self._post_job = None
        self.verify()

    def _recipe(self):
        return ArtifactDevelopmentRecipe.create(binding=self.binding, profile=self.profile,
            case_ids=self.case_ids, public_prefix=self.public_prefix, scheduling=self.scheduling,
            creation_ledger=self.creation_ledger, authorization=self.authorization,
            development_runtime=self.runtime, post_runtime=self.post_runtime,
            source_evidence=self.source_evidence,controls=self.controls)

    @property
    def layout(self):
        return self.recipe.data['maximal_case_stages']

    @property
    def post_template_id(self):
        return self.recipe.post_template_id

    def identity(self):
        return dict(schema='native-artifact-development-factory-v1', recipe=self.recipe.data,
            directory=str(self.directory), controls=self.controls.to_dict(), controller_code_sha256=self.code_sha,
            recording_transport=self.recording, qualification_passed=False)

    def verify(self):
        if self.binding.task_id.startswith('D1.'):
            from .c1_controller_capacity import require_d1_parser_capacity
            require_d1_parser_capacity(self.binding, self.profile, self.controls)
        self.binding.verify(self.package_root, self.profile)
        development = self.runtime.verify(full=False)
        task = self.binding.task_id
        post = self.post_runtime.verify(full=False) if task not in D5_TASKS else None
        from .artifact_backend import RuntimeBundle, C1_KIND, D2_OFFLINE_KIND, C2_KIND
        from .c1_native_runtime import KIND as C1_NATIVE_KIND
        from .c2_ordinary_runtime import OrdinaryRuntime
        expected_kind = (C1_NATIVE_KIND if task.startswith(('D1.', 'D3.')) else
                         C1_KIND if task == 'D2.1' else D2_OFFLINE_KIND)
        if task in D5_TASKS:
            from .d5_native_runtime import D5Runtime
            from .d5_development import D5DevelopmentContext, _verify_binding_source
            # This synchronous pass already authenticated the complete runtime
            # descriptor, including its base and context. Reuse those exact
            # returned fields, not another recursive verification of the same
            # files. Nothing survives this call or an await boundary.
            if (type(self.post_runtime) is not D5Runtime
                    or development['base_runtime'] != self.post_runtime.identity
                    or type(self.d5_context) is not D5DevelopmentContext
                    or development['d5_context'] != self.d5_context.identity):
                raise ContractError('Exact D5 development runtime/context changed')
            # runtime.verify above already verified this exact base and parsed
            # its exact context. Recheck the original binding inventory's pinned
            # bytes without recursively parsing the same base manifest again.
            _verify_binding_source(self.binding, self.post_runtime)
        elif task in CPU_TASKS:
            if type(self.post_runtime) is not cpu_runtime_class(task) or self.runtime.base.identity!=self.post_runtime.identity:
                raise ContractError('Original CPU continuation runtime changed')
        elif task in LEGACY_C2_TASKS and _legacy_profile(self.profile):
            if (type(self.post_runtime) is not RuntimeBundle or self.post_runtime.kind != C2_KIND
                    or self.runtime.base.identity != self.post_runtime.identity):
                raise ContractError('Original C2 continuation base changed')
        elif ((task in C1_TASKS and (type(self.post_runtime) is not RuntimeBundle or self.post_runtime.kind != expected_kind))
                or (task not in C1_TASKS and type(self.post_runtime) is not OrdinaryRuntime)
                or post.get('task_id') != task or post.get('profile_sha256') != self.profile.sha256):
            raise ContractError('Continuation runtime differs from exact original task/profile')
        if (self._recipe() != self.recipe or self.identity() != self._identity
                or (development['task_id'] if task in D5_TASKS else
                    self.runtime.verify(full=False)['task_id']) != self.binding.task_id):
            raise ContractError('Fixed development recipe, runtime, controls or identity changed')
        if self.code_sha is not None and digest(controller_code_identity()) != self.code_sha:
            raise ContractError('Installed development/continuation code changed')

    def capacity(self):
        """Fixed public/setup preflight; final native audits measure actual use."""
        m = self.runtime.verify(full=False)
        public_bytes = sum(((self.package_root / f.path).stat().st_size + 4095) // 4096 * 4096
                           for f in self.binding.public_files)
        from .tasks.d1_development import dependency_map
        dependencies = dependency_map(self.binding)
        dependency_bytes = sum(((self.package_root / row['path']).stat().st_size + 4095) // 4096 * 4096
                               for row in dependencies.values())
        bootstrap = sum((self.runtime.root / name).stat().st_size for name in m['files'])
        bootstrap += (self.runtime.root / self.runtime.manifest.path).stat().st_size
        if self.binding.task_id in C1_TASKS:
            setup = bootstrap + public_bytes + dependency_bytes
            runtime_required = None  # Original installer expansion is audited after setup.
            # The stage transfer combines generic dependencies and runtime warmup.
            payloads = [bootstrap + dependency_bytes, public_bytes]
            entries = len(m['files']) + 1 + len(dependencies)
        elif self.binding.task_id in CPU_TASKS:
            from .c2_cpu_transport import sealed_path
            base=self.runtime.base;original=base.verify(full=False)
            _,sealed=sealed_path(base,original)
            numerical=sum((row['bytes']+4095)//4096*4096 for row in sealed['files'].values())
            extras=sum((base.root/name).stat().st_size for name in original['files'])
            revised=not _legacy_profile(self.profile)
            setup=(2*public_bytes if revised else public_bytes)+extras+512*1024**2
            runtime_required=numerical+extras+(0 if revised else public_bytes)+512*1024**2
            payloads=[public_bytes,extras]
            entries=max(len(original['files']),len(self.binding.public_files))+1
        elif self.binding.task_id in LEGACY_C2_TASKS and _legacy_profile(self.profile):
            from .c2_legacy_runtime import capacity
            p = self.execution_profile
            value = capacity(self.runtime.base, m['legacy_dependencies'], task=self.binding.task_id,
                public_bytes=public_bytes, workspace_bytes=p.workspace_mib*1024**2,
                runtime_bytes=p.runtime_storage_mib*1024**2)
            if (value['largest_transfer_payload_upper_bytes'] > self.controls.transfer.max_bytes
                    or max(value['largest_dependency_transfer_entries'], len(self.binding.public_files)) > self.controls.transfer.max_entries):
                raise ContractError('Public package exceeds original C2 operational transfer capacity')
            return dict(value, qualification_passed=False)
        else:
            base = self.runtime.base
            original = base.verify(full=False)
            numerical = sum((row['bytes'] + 4095) // 4096 * 4096 for row in original['files'].values())
            setup = max(numerical, bootstrap, public_bytes) + 1536 * 1024**2
            runtime_required = numerical + bootstrap + public_bytes + 1024**3
            payloads = [numerical + (base.root / base.manifest.path).stat().st_size, bootstrap, public_bytes]
            entries = max(len(original['files']), len(m['files'])) + 1
        p = self.execution_profile
        if (setup > p.workspace_mib * 1024**2 or max(payloads) > self.controls.transfer.max_bytes
                or entries > self.controls.transfer.max_entries
                or len(self.binding.public_files) > self.controls.transfer.max_entries
                or (runtime_required is not None and runtime_required > p.runtime_storage_mib * 1024**2)):
            raise ContractError('Fixed public development package exceeds admitted setup/transfer capacity')
        return dict(public_allocation_upper_bytes=public_bytes, setup_workspace_required_bytes=setup,
            runtime_required_bytes=runtime_required, runtime_expansion_measured_during_setup=runtime_required is None,
            fixed_public_only=not dependencies, development_dependency_allocation_upper_bytes=dependency_bytes,
            hard_disk_quota=False, qualification_passed=False)

    def verify_job(self, job):
        """Additional exact-type gate used by the shared DevelopmentJob owner."""
        self.verify()
        if (job.backend_factory is not self or job.binding != self.binding
                or job.profile.sha256 != self.profile.sha256 or _plain(job.package_root) != self.package_root
                or job.controls != self.controls or job.backend_id != self.backend_id
                or job.case_ids != self.case_ids or job.authorization != self.authorization
                or job.launch_gate is not self.launch_check or job.post_backend_id != self.post_template_id
                or job.validator != self.validate_submission or job.post_submit_factory != self.build_post_job
                or job.max_bytes != self.profile.data['limits'].get('submission_bytes') or job.max_entries is not None
                or (job.scope == 'cluster_diagnostic' and self.recording)):
            raise ContractError('Development job escaped its exact typed recipe')
        return True

    def validate_submission(self, path):
        self.verify()
        return self.adapter.validate_submission(self.binding, path)

    def budget(self):
        self.verify()
        if self.creation_budget is None:
            self.creation_budget = PodCreationBudget(self.scheduling, ledger_path=self.creation_ledger)
        return self.creation_budget

    def __call__(self):
        if self.created:
            raise ContractError('Development lease cannot restart or retry')
        self.verify()
        self.created = True
        self.backend = ArtifactDevelopmentBackend(self)
        return self.backend

    def _released(self, accepted, released):
        self.verify()
        receipt = accepted.verify()
        released.verify(self.binding, accepted)
        if (receipt.get('binding_sha256') != self.binding.sha256
                or receipt.get('task_id') != self.binding.task_id
                or receipt.get('profile_sha256') != self.profile.sha256
                or self.backend is None or self.backend.state != 'closed' or self._release is None
                or self._accepted_receipt_sha is None or accepted.receipt_sha256 != self._accepted_receipt_sha
                or canonical_bytes(released.cleanup) != self._release):
            raise ContractError('Continuation requires this lease\'s authenticated artifact and actual release')
        return receipt

    def _derive(self, accepted, released):
        self._released(accepted, released)
        if self._continuation is None:
            if self.binding.task_id in D5_TASKS:
                from .d5_development import D5DevelopmentContinuation
                self._continuation = D5DevelopmentContinuation(self, accepted, released)
            else:
                self._continuation = ArtifactDevelopmentContinuation(self, accepted, released)
        else:
            if self.binding.task_id in D5_TASKS:
                from .d5_development import D5DevelopmentContinuation
                if type(self._continuation) is not D5DevelopmentContinuation:
                    raise ContractError('Exact D5 continuation type changed')
            self._continuation.verify(accepted, released)
        return self._continuation

    def expected_post_identity(self, accepted, released):
        if d43_case_profile(self.profile):
            from .d43_case_development import expected_post_identity
            return expected_post_identity(self, accepted, released)
        continuation = self._derive(accepted, released)
        return continuation.expected_identity()

    def build_post_job(self, accepted, released):
        if d43_case_profile(self.profile):
            from .d43_case_development import build_post_job
            return build_post_job(self, accepted, released)
        continuation = self._derive(accepted, released)
        if self._post_job is not None:
            raise ContractError('A development lease may produce only one artifact continuation')
        from .artifact import ArtifactRegistry, invocation_plan
        from .artifact_admission import ArtifactAdmission
        from .harbor_integration import ArtifactJob
        row = continuation.registration
        registry = ArtifactRegistry()
        registry.register(row)
        slots = continuation_case_slots(self.profile)
        extra = ({'retained_output_bytes': self.d5_context.identity['report_bytes']}
                 if self.binding.task_id in D5_TASKS else {})
        admission = ArtifactAdmission.create(binding=self.binding, profile=self.profile,
            controls=self.controls, backend_id=row.backend_id,
            scope='model_free_fixture' if self.recording else 'cluster_diagnostic',
            authorization_ref=self.authorization['authorization_ref'],
            not_before=self.authorization['not_before'], expires_at=self.authorization['expires_at'],
            case_ids=self.case_ids, case_chain_slots=slots, acknowledged_blockers=self.profile.blockers(),
            invocation_sha256=digest(invocation_plan(row, accepted)), **extra)
        self._post_job = ArtifactJob(registry, self.binding, self.package_root, accepted, released,
            self.controls, admission, slots, self.launch_check)
        expected = continuation.expected_identity()
        path = self.directory.parent / 'development-continuation.json'
        with path.open('xb') as out:
            out.write(canonical_bytes(expected) + b'\n')
        return self._post_job


class ArtifactDevelopmentBackend(D21DevelopmentBackend):
    """Only allocation/projection/release metadata differ from the D21 state machine."""
    async def allocate(self):
        if self.state != 'new':
            raise ContractError('Development allocation is single-use')
        self.state = 'allocating'
        f = self.factory
        f.verify()
        capacity = f.capacity()
        await asyncio.to_thread(f.runtime.verify)
        await self.authorize()
        f.directory.mkdir(parents=True, exist_ok=False)
        (f.directory / 'capacity-preflight.json').write_bytes(canonical_bytes(capacity) + b'\n')
        request = SimpleNamespace(binding=f.binding, profile=f.profile, controls=f.controls,
            directory=f.directory, invocation=SimpleNamespace(stage_id='development'))
        if f.transport_factory is not None:
            self.transport = f.transport_factory(request, f.runtime, f.execution_profile)
        else:
            from .artifact_development_transport import development_transport
            self.transport = development_transport(request, f.runtime, f.execution_profile,
                scheduling=f.scheduling, creation_budget=f.budget())
        self.transport.set_allocation_check(self.authorize)
        if f.binding.task_id in CPU_TASKS:
            self.cpu_projection=project_public(f.binding,f.package_root,f.recipe,f.directory/'projection')
            if not f.recording:self.transport.prepare_inputs(self.cpu_projection,{'/public':'public'})
        return await self.transport.allocate()

    async def setup(self):
        if self.state != 'allocating' or self.transport is None:
            raise ContractError('Development setup requires its original allocation')
        f = self.factory
        f.verify()
        root = (self.cpu_projection if f.binding.task_id in CPU_TASKS else
                project_public(f.binding, f.package_root, f.recipe, f.directory / 'projection'))
        (f.directory / 'public-projection.json').write_bytes(canonical_bytes(dict(
            recipe_sha256=f.recipe.sha256, files=f.recipe.data['public_files'], private_files=[],
            development_dependencies=f.recipe.data.get('development_dependencies', {}))) + b'\n')
        result = await self.transport.setup(root)
        f.verify()
        self.state = 'active'
        return result

    async def collect_submission(self, destination, protection, seconds):
        self._stopped_snapshot = None
        await super().collect_submission(destination, protection, seconds)
        from .lifecycle import inventory
        files = await asyncio.to_thread(inventory, destination, max_bytes=None,
            max_entries=None, protection=protection)
        self._ready('paused')
        self._stopped_snapshot = canonical_bytes(files)

    async def resume_writers(self, seconds):
        result = await super().resume_writers(seconds)
        self._stopped_snapshot = None
        return result

    def bind_accepted(self, accepted):
        """Called synchronously by the trusted controller after actual submit."""
        self._ready('paused')
        f = self.factory
        receipt = accepted.verify()
        files = canonical_bytes({row['path']: row['sha256'] for row in receipt['files']})
        if (f.backend is not self or f._accepted_receipt_sha is not None
                or getattr(self, '_stopped_snapshot', None) != files
                or receipt.get('binding_sha256') != f.binding.sha256
                or receipt.get('task_id') != f.binding.task_id
                or receipt.get('profile_sha256') != f.profile.sha256):
            raise ContractError('Acceptance must bind this lease\'s current stopped snapshot exactly once')
        proof = dict(accepted_receipt_sha256=accepted.receipt_sha256,
            snapshot_inventory_sha256=digest(receipt['files']), recipe_sha256=f.recipe.sha256)
        with (f.directory / 'accepted-development.json').open('xb') as out:
            out.write(canonical_bytes(proof) + b'\n')
        f._accepted_receipt_sha = accepted.receipt_sha256

    async def close(self):
        self.state = 'closing'
        clean = True if self.transport is None else await self.transport.close()
        self.state = 'closed' if clean is True else 'unknown'
        value = dict(cleanup_confirmed=clean is True, backend=self.factory.backend_id,
            task_id=self.factory.binding.task_id, recipe_sha256=self.factory.recipe.sha256)
        if clean is True and d43_case_profile(self.factory.profile):
            from .d43_case_development import independent_release
            value = await independent_release(self.factory, value)
            if value.get('cleanup_confirmed') is not True:
                self.state = 'unknown'
        if clean is True and value.get('cleanup_confirmed') is True:
            self.factory._release = canonical_bytes(value)
        return value


class ArtifactDevelopmentContinuation:
    """One authenticated accepted artifact; no resource or window renewal."""
    def __init__(self, owner, accepted, released):
        if type(owner) is not ArtifactDevelopmentFactory:
            raise ContractError('Exact typed development owner required')
        owner._released(accepted, released)
        self.owner, self.accepted, self.released = owner, accepted, released
        self.accepted_sha = accepted.receipt_sha256
        self.release_sha = digest(asdict(released))
        self.registration = self._registration()

    def identity(self):
        f = self.owner
        return dict(schema='harbor-artifact-development-continuation-v1', recipe_sha256=f.recipe.sha256,
            accepted_receipt_sha256=self.accepted_sha, released_development_sha256=self.release_sha,
            authorization=f.authorization, scheduling=f.scheduling.data, creation_ledger=str(f.creation_ledger),
            maximal_case_stages=f.layout, development_seconds=3600, development_deadline_reset=False)

    def verify(self, accepted=None, released=None):
        f = self.owner
        accepted = self.accepted if accepted is None else accepted
        released = self.released if released is None else released
        f._released(accepted, released)
        if accepted.receipt_sha256 != self.accepted_sha or digest(asdict(released)) != self.release_sha:
            raise ContractError('Accepted content or development release changed after continuation binding')

    def verify_for(self, *, binding, profile, case_ids, runtime, scheduling, creation_ledger, post_units):
        self.verify()
        f = self.owner
        if (binding != f.binding or profile.sha256 != f.profile.sha256 or tuple(case_ids) != f.case_ids
                or runtime.identity != f.post_runtime.identity or scheduling != f.scheduling
                or _plain(creation_ledger) != f.creation_ledger or post_units != len(f.recipe.post_layout)
                or scheduling.data['units'] != post_units + 1 or scheduling.data['max_attempts'] != 1):
            raise ContractError('Continuation changed original stages, queue, creation ledger or runtime')

    def budget(self):
        self.verify()
        return self.owner.budget()

    def _registration(self):
        from .artifact import ArtifactRegistration
        f = self.owner
        task = f.binding.task_id
        invocations = f.adapter.post_submit_stages(f.binding, self.accepted.verify())
        layout = [[case, i.stage_id] for case in f.case_ids for i in invocations if i.case_key in (None, case)]
        if layout != f.recipe.post_layout:
            raise ContractError('Authenticated original plan differs from fixed post-stage layout')
        common = dict(binding=f.binding, profile=f.profile, invocations=invocations, case_ids=f.case_ids,
            launch_check=f.launch_check, scheduling=f.scheduling, creation_ledger=f.creation_ledger,
            transport_factory=f.post_transport_factory, continuation=self)
        terminal = None
        if task.startswith(('D1.', 'D3.')):
            from .c1_native_backend import C1BackendFactory
            factory = C1BackendFactory(f.post_runtime, **common)
            if task.startswith('D1.'):
                reports = f.adapter.report_outputs
                terminal = f.adapter.terminal_policy(f.binding)
            else:
                from .tasks.d3_artifact import REPORT
                reports = {'judge': (REPORT,)}
        elif task.startswith('D2.'):
            from .artifact_development_transport import D2ContinuationFactory
            factory = D2ContinuationFactory(f.post_runtime, **common)
            reports = {'judge': ('report.json',)}
        elif task=='D6.2':
            from .d62_artifact_backend import D62ArtifactFactory
            factory=D62ArtifactFactory(f.post_runtime,**common)
            reports={'judge':('native.json',)}
        elif task=='D6.5':
            from .d65_artifact_backend import D65ArtifactFactory
            factory=D65ArtifactFactory(f.post_runtime,**common)
            reports={'judge':('native.json',)}
        elif task in LEGACY_C2_TASKS and _legacy_profile(f.profile):
            from .c2_legacy_development import LegacyContinuationFactory
            from .c2_ordinary_native import installed_adapter as ordinary
            _, capture, reports = ordinary(f.package_root, f.binding, f.profile)
            factory = LegacyContinuationFactory(f.post_runtime, capture_bytes=capture, **common)
        else:
            from .c2_ordinary_native import installed_adapter as ordinary
            from .c2_ordinary_backend import OrdinaryFactory
            _, capture, reports = ordinary(f.package_root, f.binding, f.profile)
            factory = OrdinaryFactory(f.post_runtime, capture_bytes=capture, **common)
        return ArtifactRegistration(f.binding, f.profile, f.adapter, factory.backend_id, factory,
            'model_free_fixture' if f.recording else 'cluster_diagnostic', reports, f.launch_check,
            terminal_policy=terminal)

    def expected_identity(self):
        from .artifact import invocation_plan
        self.verify()
        return dict(backend_id=self.registration.backend_id,
            invocation_sha256=digest(invocation_plan(self.registration, self.accepted)),
            continuation=self.identity())
