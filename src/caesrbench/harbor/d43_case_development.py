"""Exact new cloth development continuation; original grant and ledger only."""
from dataclasses import asdict
from pathlib import Path

from .schema import ContractError, digest
from .tasks.d4_case_config import VERSION


def verify_factory(factory):
    from .artifact_development_backend import ArtifactDevelopmentFactory
    from .c2_ordinary_runtime import selected_profile
    if (type(factory) is not ArtifactDevelopmentFactory or factory.binding.task_id != 'D4.3'
            or factory.profile.sha256 != selected_profile('D4.3', revision=VERSION).sha256
            or factory.recording or factory.case_ids != tuple(factory.binding.case_ids)
            or len(factory.case_ids) != 12 or factory.scheduling.data['units'] != 25
            or factory.scheduling.data['max_attempts'] != 1 or factory.controls.pod_create_seconds is None):
        raise ContractError('Exact complete new D43 development factory and original 25-unit grant required')
    return factory


def bind_development_clock(backend, session):
    from .artifact_development_backend import ArtifactDevelopmentBackend
    from .development import DevelopmentSession
    from .d43_case_development_owner import DevelopmentClient
    if type(backend) is not ArtifactDevelopmentBackend or type(session) is not DevelopmentSession:
        raise ContractError('Exact already-issued development session required')
    f=verify_factory(backend.factory)
    if (f.backend is not backend or backend.state != 'active' or session.binding != f.binding
            or session.profile.sha256 != f.profile.sha256 or session.start_receipt.get('development_seconds') != 3600
            or getattr(backend, '_d43_clock', None) is not None):
        raise ContractError('Original D43 development clock cannot reset')
    backend._d43_clock=session.deadline
    DevelopmentClient(f.directory.parent).budget(session.deadline.end-3600, session.deadline.end)


async def independent_release(factory, cleanup):
    from .d43_case_development_owner import DevelopmentClient, read
    f=verify_factory(factory)
    # Even failure/cancellation needs the independent parent to recover ownership.
    audit=f.directory/'backend'/'ownership.json'
    if not audit.exists():
        if f._accepted_receipt_sha is not None:raise ContractError('Accepted development has no owned resource')
        return cleanup
    owned=read(audit)
    proof=await DevelopmentClient(f.directory.parent).release(owned['uid'],
        accepted_sha=f._accepted_receipt_sha, backend_closed=cleanup.get('cleanup_confirmed') is True)
    return dict(cleanup, cleanup_confirmed=proof['cleanup_confirmed'], independent_case_development=proof)


class D43CaseContinuation:
    """Parent can derive inert identity; only the original worker can spend budget."""
    def __init__(self, owner, accepted, released, *, parent=False):
        self.owner=verify_factory(owner);self.accepted=accepted;self.released=released;self.parent=parent
        self.accepted_sha=accepted.receipt_sha256;self.release_sha=digest(asdict(released))
        self.verify()
        from .d43_case_native import planning_registration
        self.registration=planning_registration(**self.arguments())

    def arguments(self):
        f=self.owner
        return dict(binding=f.binding,profile=f.profile,package_root=f.package_root,accepted=self.accepted,
            runtime=f.post_runtime,scheduling=f.scheduling,creation_ledger=f.creation_ledger,
            case_ids=f.case_ids,gate=f.launch_check,continuation=self)

    def identity(self):
        f=self.owner
        return dict(schema='harbor-d43-case-development-continuation-v1',recipe_sha256=f.recipe.sha256,
            accepted_receipt_sha256=self.accepted_sha,released_development_sha256=self.release_sha,
            authorization=f.authorization,scheduling=f.scheduling.data,creation_ledger=str(f.creation_ledger),
            maximal_case_stages=f.layout,development_seconds=3600,development_deadline_reset=False)

    def verify(self, accepted=None, released=None):
        from .d43_case_development_owner import validate_release, read, SCOPE
        f=verify_factory(self.owner);a=self.accepted if accepted is None else accepted;r=self.released if released is None else released
        receipt=a.verify();r.verify(f.binding,a)
        if (a.receipt_sha256!=self.accepted_sha or digest(asdict(r))!=self.release_sha
                or receipt['profile_sha256']!=f.profile.sha256 or receipt['binding_sha256']!=f.binding.sha256):
            raise ContractError('Cloth continuation accepted/released identity changed')
        scope=read(f.directory.parent/SCOPE);proof=r.cleanup.get('independent_case_development')
        validate_release(proof,scope,a.receipt_sha256)
        if read(f.directory.parent/'case-development-release.json')!=proof:
            raise ContractError('Continuation lacks the original independent release')
        if self.parent:f.verify()
        else:f._released(a,r)

    def verify_for(self, *, binding, profile, case_ids, runtime, scheduling, creation_ledger, post_units):
        self.verify();f=self.owner
        if (binding!=f.binding or profile.sha256!=f.profile.sha256 or tuple(case_ids)!=f.case_ids
                or runtime.identity!=f.post_runtime.identity or scheduling!=f.scheduling
                or Path(creation_ledger)!=f.creation_ledger or post_units!=24):
            raise ContractError('Cloth continuation escaped original resource plan')

    def budget(self):
        self.verify()
        if self.parent:raise ContractError('Inert parent plan cannot allocate resources')
        return self.owner.budget()

    def expected_identity(self):
        from .artifact import invocation_plan
        self.verify()
        return dict(backend_id=self.registration.backend_id,
            invocation_sha256=digest(invocation_plan(self.registration,self.accepted,planning_only=True)),
            continuation=self.identity())

    def admission(self):
        from .artifact_admission import ArtifactAdmission
        f=self.owner;e=self.expected_identity()
        return ArtifactAdmission.create(binding=f.binding,profile=f.profile,controls=f.controls,
            backend_id=e['backend_id'],scope='cluster_diagnostic',authorization_ref=f.authorization['authorization_ref'],
            not_before=f.authorization['not_before'],expires_at=f.authorization['expires_at'],case_ids=f.case_ids,
            case_chain_slots=2,acknowledged_blockers=f.profile.blockers(),invocation_sha256=e['invocation_sha256'])


def derive(factory, accepted, released):
    f=verify_factory(factory);f._released(accepted,released)
    if f._continuation is None:f._continuation=D43CaseContinuation(f,accepted,released)
    if type(f._continuation) is not D43CaseContinuation:raise ContractError('Old batch continuation is not new cloth')
    f._continuation.verify(accepted,released)
    return f._continuation


def expected_post_identity(factory, accepted, released):
    return derive(factory,accepted,released).expected_identity()


def build_post_job(factory, accepted, released):
    from .artifact import ArtifactRegistry
    from .d43_case_native import registration
    from .d43_case_development_owner import DevelopmentClient
    from .harbor_integration import ArtifactJob
    f=verify_factory(factory);c=derive(f,accepted,released)
    if f._post_job is not None:raise ContractError('Original development continuation is single-use')
    admission=c.admission()
    owner=DevelopmentClient(f.directory.parent).open_post(c,admission)
    row=registration(**c.arguments(),owner=owner,admission=admission)
    registry=ArtifactRegistry();registry.register(row)
    job=ArtifactJob(registry,f.binding,f.package_root,accepted,released,f.controls,admission,2,f.launch_check)
    job.identity();f._post_job=job
    return job
