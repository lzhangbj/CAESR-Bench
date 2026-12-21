"""Authenticated native development release carrying the original outer ledger."""
from __future__ import annotations

from dataclasses import asdict
import json
import math

from .c3_session import C3Session,_root
from .pipeline import ReleasedDevelopment
from .schema import ContractError,FileIdentity,canonical_bytes,digest


def authenticate_release(job,session,frozen,released):
    from .c3_agent_job import NativeC3AgentJob
    from .c3_agent_backend import NativeC3AgentBackend
    from .c3_native_handoff import verify_native_cleanup
    if (type(job) is not NativeC3AgentJob or type(session) is not C3Session
            or type(session.backend) is not NativeC3AgentBackend or session.backend.job is not job
            or session.request!=job.request or session.state!='closed'
            or type(released) is not ReleasedDevelopment or released.cleanup!=session.cleanup
            or released.cleanup.get('cleanup_confirmed') is not True):
        raise ContractError('Actual closed owned native development release required')
    released.verify(job.request.binding,frozen.accepted);frozen.verify(job.request)
    native=session.cleanup.get('resources',{}).get('native_evidence')
    if not isinstance(native,dict) or set(native)!={'path','sha256'}:raise ContractError('Native owner proof required before continuation')
    path=_root(native['path']);FileIdentity(path.name,native['sha256']).verify(path.parent)
    proof=json.loads(path.read_bytes())
    if (path!=session.backend.directory/'owner-proof.json' or proof.get('fixture_transport') is not False
            or proof.get('request_sha256')!=job.request.sha256 or proof.get('mode')!='development'
            or proof.get('binding_sha256')!=job.request.binding.sha256 or proof.get('context_sha256')!=job.request.context.sha256
            or proof.get('clock')!=session.active_clock.wire or proof.get('accepted_receipt_sha256') is not None
            or proof.get('runtime_manifest_sha256')!=job.runtime.manifest_sha256
            or proof.get('resources')!=[asdict(r) for r in session.owned.values()]):
        raise ContractError('Native released owner proof differs from this development session')
    verify_native_cleanup(proof['resources'],proof['native_backend'],proof['independent_api'],audit_files=proof['audit_files'])
    return ReleasedDevelopment(job.request.binding.sha256,frozen.accepted.receipt_sha256,
        dict(cleanup_confirmed=True,resources=proof['resources'],native_backend=proof['native_backend'],
            independent_api=proof['independent_api'],development_owner_proof=native,
            original_release_sha256=digest(released.cleanup)))


class NativeC3Continuation:
    def __init__(self,job,session,frozen,release,requests,creation_budget,queue_left):
        from .scheduling import PodCreationBudget
        if type(creation_budget) is not PodCreationBudget or creation_budget is not session.backend.creation_budget:
            raise ContractError('Continue the exact original outer Pod ledger')
        if (type(queue_left) not in (int,float) or not math.isfinite(queue_left)
                or not 0<queue_left<=job.controls.queue_seconds or queue_left!=session.backend.queue_left
                or len(creation_budget.claims)!=2):
            raise ContractError('Native continuation requires two consumed development slots and remaining original queue')
        # Rebuild from the original release, never accept an independently supplied flag.
        original=ReleasedDevelopment(job.request.binding.sha256,frozen.accepted.receipt_sha256,session.cleanup)
        if authenticate_release(job,session,frozen,original)!=release:
            raise ContractError('Continuation release differs from original native owner proof')
        self.job=job;self.session=session;self.frozen=frozen;self.release=release;self.requests=tuple(requests)
        self.creation_budget=creation_budget;self.initial_queue_left=queue_left
        self._job_identity=digest(job.identity());self._prefix=canonical_bytes(creation_budget.claims).decode()
        self._identity=canonical_bytes(dict(schema='harbor-c3-native-continuation-v1',agent_job_sha256=self._job_identity,
            development_request_sha256=job.request.sha256,development_clock= session.active_clock.wire,
            requests=[r.sha256 for r in requests],release_sha256=digest(release.cleanup),
            accepted_receipt_sha256=frozen.accepted.receipt_sha256,native_freeze_sha256=frozen.native_receipt.sha256,
            scheduling=job.scheduling.data,ledger_path=str(creation_budget.path),
            development_claims=json.loads(self._prefix),initial_remaining_queue_seconds=queue_left)).decode()
        self.verify()

    def verify(self):
        from .c3_native_backend import development_provenance
        if (digest(self.job.identity())!=self._job_identity or self.session.state!='closed'
                or self.session.backend.job is not self.job or self.creation_budget is not self.session.backend.creation_budget
                or self.creation_budget.scope!=self.job.scheduling
                or self.creation_budget.claims[:2]!=json.loads(self._prefix)):
            raise ContractError('Native continuation owner or original ledger changed')
        stored=json.loads(_root(self.creation_budget.path).read_bytes())
        if stored!=dict(schema='harbor-pod-creation-ledger-v1',scope=self.job.scheduling.data,
                scope_sha256=self.job.scheduling.sha256,claims=self.creation_budget.claims):
            raise ContractError('Native continuation durable Pod ledger drift')
        data=json.loads(self._identity)
        if (data['requests']!=[r.sha256 for r in self.requests] or data['release_sha256']!=digest(self.release.cleanup)
                or data['initial_remaining_queue_seconds']!=self.initial_queue_left):
            raise ContractError('Native continuation immutable inputs changed')
        original=ReleasedDevelopment(self.job.request.binding.sha256,self.frozen.accepted.receipt_sha256,self.session.cleanup)
        if authenticate_release(self.job,self.session,self.frozen,original)!=self.release:
            raise ContractError('Native continuation original cleanup changed')
        first=self.requests[0]
        if (first.mode not in ('replay','policy') or tuple(r.case_id for r in self.requests)!=self.job.request.binding.case_ids
                or any(r.development!=self.release or r.binding!=self.job.request.binding or r.controls!=self.job.controls for r in self.requests)
                or len(self.job.layout())!=2+sum(len(r.stage_ids) for r in self.requests)):
            raise ContractError('Native continuation must retain the complete original final role set')
        for request in self.requests:self.frozen.verify(request);development_provenance(request)
        return data

    def identity(self):return self.verify()
