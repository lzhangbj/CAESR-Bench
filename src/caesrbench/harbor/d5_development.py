"""Exact D5.1/D5.3 metadata and current-lease continuation.

The ordinary D5 post-only provider remains unchanged when continuation is None.
No maintainer-import receipt can instantiate this development continuation.
"""
from dataclasses import dataclass
from pathlib import Path

from .artifact_development_backend import ArtifactDevelopmentContinuation, ArtifactDevelopmentFactory
from .schema import ContractError, canonical_bytes

TASKS = ('D5.1', 'D5.3')
CONTEXT = 'harbor-d5-development-context-v1'
CONTINUATION = 'harbor-d5-development-continuation-v1'


def _verify_binding_source(binding,runtime):
    """Compare the original inventory after this call verified runtime metadata.

    Keep the standalone post-only verifier and its pinned helper bytes intact.
    This private synchronous subcheck is only used by the development factory.
    """
    import json
    from .d5_native_runtime import SOURCES
    from .schema import FileIdentity
    task=binding.task_id
    if task not in TASKS:raise ContractError('Exact D5 runtime binding required')
    name,sha=SOURCES[task]
    FileIdentity('source_manifest.json',sha).verify(runtime.root)
    source=json.loads((runtime.root/'source_manifest.json').read_bytes())
    expected={name:sha}
    if task=='D5.1':expected.update({'assets/runtimes/shared-cpu/'+n:v for n,v in source['files'].items()})
    else:expected.update({'assets/runtimes/D5.3/'+n.removeprefix('runtime/'):v
        for n,v in source.items() if n.startswith('runtime/')})
    if {f.path:f.sha256 for f in binding.runtime_files}!=expected:
        raise ContractError('D5 runtime differs from complete original binding inventory')


@dataclass(frozen=True)
class D5DevelopmentContext:
    _json: str

    @classmethod
    def from_dict(cls, value):
        if (type(value) is not dict or set(value) != {'schema', 'task_id', 'manifest', 'public', 'report_bytes'}
                or value['schema'] != CONTEXT or value['task_id'] not in TASKS
                or type(value['report_bytes']) is not int or not 0 < value['report_bytes'] <= 16 * 1024**2):
            raise ContractError('Exact D5 development metadata and report protection required')
        for name in ('manifest', 'public'):
            if type(value[name]) is not dict or set(value[name]) != {'path', 'sha256'}:
                raise ContractError('Exact pinned D5 development metadata descriptor required')
            from .artifact_backend import _plain
            from .schema import FileIdentity
            path = _plain(value[name]['path'])
            FileIdentity(path.name, value[name]['sha256'])
        result = cls(canonical_bytes(value).decode())
        result.verify()
        return result

    @property
    def identity(self):
        import json
        return json.loads(self._json)

    def verify(self):
        from .d5_native_provider import pinned_manifest
        from .c2_public import PreparedC2Public
        value = self.identity
        manifest = pinned_manifest(value['manifest'])
        public = PreparedC2Public(Path(value['public']['path']), value['public']['sha256'])
        receipt = public.receipt()
        if value['task_id'] not in manifest.get('tasks', {}) or receipt.get('task_id') != value['task_id']:
            raise ContractError('D5 public/manifest task substitution')
        return manifest, public

    def adapter(self, binding, profile, package_root):
        from .d5_native_binding import installed_adapter
        if binding.task_id != self.identity['task_id']:
            raise ContractError('D5 development context belongs to another task')
        manifest, public = self.verify()
        return installed_adapter(package_root, binding, profile, manifest, public)


def context_for(runtime, task):
    from .artifact_development_runtime import ArtifactDevelopmentRuntime
    if type(runtime) is not ArtifactDevelopmentRuntime or task not in TASKS:
        raise ContractError('Exact D5 development runtime required')
    value = runtime.verify(full=False)
    context = D5DevelopmentContext.from_dict(value.get('d5_context'))
    if value['task_id'] != task or context.identity['task_id'] != task:
        raise ContractError('D5 context/runtime task mismatch')
    return context


def _owner_type(owner):
    from .d5_native_runtime import D5Runtime, selected_profile
    if (type(owner) is not ArtifactDevelopmentFactory or owner.binding.task_id not in TASKS
            or type(owner.post_runtime) is not D5Runtime
            or owner.profile.sha256 != selected_profile(owner.binding.task_id).sha256):
        raise ContractError('Exact D5 development owner/profile/runtime required')


def _owner_context(owner):
    if type(owner.d5_context) is not D5DevelopmentContext:
        raise ContractError('D5 development context changed')
    if owner.scheduling.data['units'] != 1 + len(owner.recipe.post_layout):
        raise ContractError('D5 development recipe or original creation scope changed')
    return owner.d5_context


def verify_owner(owner):
    """Used by the shared continuation gate before selecting the D5 type."""
    _owner_type(owner)
    owner.verify()
    return _owner_context(owner)


class D5DevelopmentContinuation(ArtifactDevelopmentContinuation):
    def __init__(self, owner, accepted, released):
        self.context_identity = verify_owner(owner).identity
        super().__init__(owner, accepted, released)

    def identity(self):
        value = super().identity()
        value.update(schema=CONTINUATION, d5_context=self.context_identity,
            original_case_chain_slots=self.owner.profile.data['topology']['case_chain_slots'])
        return value

    def verify(self, accepted=None, released=None):
        _owner_type(self.owner)
        # _released performs owner.verify plus fresh accepted/released checks.
        # Consume that synchronous verification here; retain no result or cache.
        super().verify(accepted, released)
        if _owner_context(self.owner).identity != self.context_identity:
            raise ContractError('D5 continuation metadata changed')

    def _registration(self):
        from .artifact import ArtifactRegistration
        from .d5_native_backend import D5Factory
        f = self.owner
        invocations = f.adapter.post_submit_stages(f.binding, self.accepted.verify())
        layout = [[case, row.stage_id] for case in f.case_ids for row in invocations
                  if row.case_key in (None, case)]
        if layout != f.recipe.post_layout:
            raise ContractError('D5 accepted commands changed original stage layout')
        factory = D5Factory(f.post_runtime, binding=f.binding, profile=f.profile,
            invocations=invocations, case_ids=f.case_ids, launch_check=f.launch_check,
            scheduling=f.scheduling, creation_ledger=f.creation_ledger,
            report_bytes=self.context_identity['report_bytes'], transport_factory=f.post_transport_factory,
            continuation=self)
        return ArtifactRegistration(f.binding, f.profile, f.adapter, factory.backend_id, factory,
            'model_free_fixture' if f.recording else 'cluster_diagnostic',
            {'judge': ('report.json',)}, f.launch_check)
