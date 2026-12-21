"""Trusted native-tool development and explicit acceptance before artifact jobs.

Task operations stay in an injected backend. This controller has no local shell
fallback. Native D2.1 allocation requires the exact development ownership layout
in the independent Harbor supervisor.
"""
from __future__ import annotations
import asyncio
import base64
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import stat
import time

from .tool_feedback import command_feedback
from .tool_errors import RecoverableToolError, record_failure, tool_call
from .development import DevelopmentSession
from .lifecycle import AcceptanceError, CandidateSubmissionError
from .pipeline import ReleasedDevelopment, prepare_backend
from .schema import ContractError, canonical_bytes, digest


def _tool(name, description, properties):
    return dict(name=name,description=description,inputSchema=dict(type='object',properties=properties,
                required=list(properties),additionalProperties=False))

TOOLS=(
    _tool('exec','Execute argv only in the isolated task workspace; all children stop on return.',
          {'argv':{'type':'array','items':{'type':'string'},'minItems':1},'seconds':{'type':'number','exclusiveMinimum':0}}),
    _tool('read_image','Read a public/work still PNG, JPEG, WebP or BMP as a derived RGB PNG viewing preview (512px, 1 MiB); original unchanged. Minimal runtimes without Pillow preview RGB8 PNG only.',{'path':{'type':'string'}}),
    _tool('get_time','Query the unchanged development deadline without advancing task simulation.',{}),
    _tool('submit','Explicitly stop writers, freeze and validate the submission; prose is not submission.',{}),
)


@dataclass(frozen=True)
class DevelopmentJob:
    binding: object
    profile: object
    package_root: Path
    controls: object
    backend_id: str
    backend_factory: object
    validator: object
    harness: object
    post_submit_factory: object
    post_backend_id: str
    case_ids: tuple[str,...]
    max_bytes: int | None
    max_entries: int | None
    authorization: dict
    scope: str = 'model_free_fixture'
    launch_gate: object = None

    @property
    def development_seconds(self):
        from .d54_development_backend import D54DevelopmentFactory
        return self.backend_factory.development_seconds if type(self.backend_factory) is D54DevelopmentFactory else 3600

    def identity(self):
        self.binding.verify(self.package_root,self.profile)
        stages=[s for s in self.profile.stages if s.data['kind']=='development']
        if (self.profile.data['execution_mode']!='artifact' or len(stages)!=1 or stages[0].data['active_seconds']!=3600
                or self.binding.stage_files(stages[0].stage_id)['private']):
            raise ContractError('Exact artifact development profile with public-only inputs required')
        if self.scope not in ('model_free_fixture','cluster_diagnostic'):
            raise ContractError('Explicit development diagnostic scope required')
        a=self.authorization
        if set(a)!={'not_before','expires_at','authorization_ref'} or not isinstance(a['authorization_ref'],str) or not a['authorization_ref']:
            raise ContractError('Explicit finite development authorization required')
        import math
        if (any(type(a[k]) not in (int,float) or not math.isfinite(a[k]) for k in ('not_before','expires_at'))
                or not 0<a['expires_at']-a['not_before']):raise ContractError('Finite authorization window required')
        from .allocation_policy import artifact_envelope,validate_window
        window=(artifact_envelope(self.binding.task_id,self.profile,self.controls,self.case_ids,
            summary_seconds=getattr(self.backend_factory,'summary_seconds',120))
            if self.controls.pod_create_seconds is not None else None)
        validate_window(a['not_before'],a['expires_at'],window['maximum_window_seconds'] if window else 86400)
        if (not self.case_ids or len(set(self.case_ids))!=len(self.case_ids) or not set(self.case_ids)<=set(self.binding.case_ids)
                or not self.backend_id or not self.post_backend_id):raise ContractError('Pinned backend and case selection required')
        for value in (self.max_bytes,self.max_entries):
            if value is not None and (type(value) is not int or value<=0):raise ContractError('Explicit application limits required')
        if self.max_bytes!=self.profile.data['limits'].get('submission_bytes'):
            raise ContractError('Submission byte cap must match the unchanged task profile')
        from dataclasses import asdict
        value=dict(binding_sha256=self.binding.sha256,profile_sha256=self.profile.sha256,scope=self.scope,
            controls=self.controls.to_dict(),backend_id=self.backend_id,post_backend_id=self.post_backend_id,
            selected_case_ids=list(self.case_ids),development_seconds=self.development_seconds,authorization=dict(a),
            submission_limits=dict(max_bytes=self.max_bytes,max_entries=self.max_entries),harness=self.harness.identity())
        if window is not None:value['allocation_authorization']=window
        from .artifact_development_backend import ArtifactDevelopmentFactory
        if type(self.backend_factory) is ArtifactDevelopmentFactory:
            self.backend_factory.verify_job(self)
            value['artifact_development']=self.backend_factory.identity()
        from .d43_development import D43DevelopmentFactory
        if type(self.backend_factory) is D43DevelopmentFactory:
            self.backend_factory.verify_job(self)
            value['d43_development']=self.backend_factory.identity()
        from .d52_development import D52DevelopmentFactory
        if type(self.backend_factory) is D52DevelopmentFactory:
            self.backend_factory.verify_job(self)
            value['d52_development']=self.backend_factory.identity()
        from .d55_development import D55DevelopmentFactory
        if type(self.backend_factory) is D55DevelopmentFactory:
            self.backend_factory.verify_job(self)
            value['d55_development']=self.backend_factory.identity()
        from .d54_development_backend import D54DevelopmentFactory
        if type(self.backend_factory) is D54DevelopmentFactory:
            self.backend_factory.verify_job(self)
            value['d54_development']=self.backend_factory.identity()
        return value

    def check(self):
        identity=self.identity()
        if not self.authorization['not_before']<=time.time()<self.authorization['expires_at']:
            raise ContractError('Development allocation window expired')
        if self.scope=='cluster_diagnostic':
            from .development_backend import D21DevelopmentFactory
            from .native_harness import ClaudeNativeHarness
            from .codex_harness import CodexNativeHarness
            from .hosted_harness import HostedDevelopmentHarness
            from .artifact_development_backend import ArtifactDevelopmentFactory
            from .d43_development import D43DevelopmentFactory
            from .d54_development_backend import D54DevelopmentFactory
            if type(self.backend_factory) is D54DevelopmentFactory:
                from .d54_shell_controller import CONTRACT as SHELL_CONTRACT
                allowed=(ClaudeNativeHarness,HostedDevelopmentHarness)
                if self.backend_factory.interface==SHELL_CONTRACT:allowed+= (CodexNativeHarness,)
                if (type(self) is not DevelopmentJob or type(self.harness) not in allowed
                        or self.harness.allow_live is not True or self.launch_gate is None):
                    raise ContractError('D54 requires its exact supported restricted-tool harness and owner')
                # identity() just performed this exact factory's complete
                # verification in the same synchronous call.
                if identity.get('d54_development') != self.backend_factory.identity():
                    raise ContractError('D54 development identity changed during synchronous check')
                return identity
            from .d52_development import D52DevelopmentFactory
            from .d55_development import D55DevelopmentFactory
            from .pod_harness import ClaudePodHarness
            if type(self.backend_factory) in (ArtifactDevelopmentFactory,D43DevelopmentFactory,D52DevelopmentFactory,D55DevelopmentFactory):
                if type(self.harness) is ClaudePodHarness and (type(self.backend_factory) is not ArtifactDevelopmentFactory
                        or not self.binding.task_id.startswith(('D1.','D2.','D3.'))):
                    raise ContractError('In-Pod harness pilot is implemented for C1 native development only')
                if (type(self.harness) not in (ClaudeNativeHarness,CodexNativeHarness,HostedDevelopmentHarness,ClaudePodHarness)
                        or self.harness.allow_live is not True or self.launch_gate is None):
                    raise ContractError('Exact supervised native artifact development harness required')
                if (type(self) is DevelopmentJob and type(self.backend_factory) is ArtifactDevelopmentFactory
                        and self.binding.task_id in ('D5.1','D5.3')):
                    # identity() above already ran this exact factory's complete
                    # verify_job in this synchronous call. Keep its authenticated
                    # result local; every later check starts over, including all
                    # allocation/window/acceptance and release checks.
                    if identity.get('artifact_development') != self.backend_factory.identity():
                        raise ContractError('D5 development identity changed during synchronous check')
                elif type(self) is DevelopmentJob and type(self.backend_factory) is D55DevelopmentFactory:
                    # identity() already verified this exact factory/job in the
                    # same synchronous operation; do not repeat its metadata walk.
                    if identity.get('d55_development') != self.backend_factory.identity():
                        raise ContractError('D5.5 development identity changed during synchronous check')
                else:
                    self.backend_factory.verify_job(self)
                return identity
            if (type(self.backend_factory) is not D21DevelopmentFactory or self.binding.task_id!='D2.1'
                    or self.backend_factory.transport_factory is not None or self.launch_gate is None
                    or self.backend_factory.launch_check is not self.launch_gate
                    or self.backend_id!=self.backend_factory.backend_id
                    or self.case_ids!=('D2.1',) or type(self.harness) not in (ClaudeNativeHarness,CodexNativeHarness,HostedDevelopmentHarness)
                    or self.harness.allow_live is not True):
                raise ContractError('Only the exact supervised native D2.1 development route is implemented')
            self.backend_factory.verify()
            return identity
        if identity['harness']['model_calls_allowed']:
            raise ContractError('Model-backed development requires the production supervised route')
        return identity

    def artifact_job(self,accepted,released):
        from .d55_development import D55DevelopmentFactory,D55DevelopmentContinuation
        if type(self.backend_factory) is D55DevelopmentFactory:
            from .harbor_integration import ArtifactJob
            from .d55_native_backend import D55Factory,D55NativeGroupFactory
            from .d55_native_owner import CASE_CHAIN_SLOTS
            factory=self.backend_factory;factory.verify_job(self)
            expected=factory.expected_post_identity(accepted,released)
            job=self.post_submit_factory(accepted,released)
            if type(job) is not ArtifactJob:raise ContractError('D5.5 requires the exact original ArtifactJob')
            row=job.registry.resolve(self.binding);post=row.backend_factory
            if type(post) is not D55Factory:raise ContractError('D5.5 requires its exact original group factory')
            continuation=post.continuation;identity=job.identity()
            if (job.binding!=self.binding or job.package_root!=self.package_root or job.accepted!=accepted
                    or job.development!=released or job.controls!=self.controls or job.launch_gate is not self.launch_gate
                    or row.profile.sha256!=self.profile.sha256 or identity['scope']!=self.scope
                    or identity['backend_id']!=expected['backend_id'] or tuple(identity['selected_case_ids'])!=self.case_ids
                    or job.admission.data['not_before']!=self.authorization['not_before']
                    or job.admission.data['expires_at']!=self.authorization['expires_at']
                    or job.admission.data['invocation_sha256']!=expected['invocation_sha256']
                    or type(job.case_chain_slots) is not int or job.case_chain_slots!=CASE_CHAIN_SLOTS or type(row.resource_group_factory) is not D55NativeGroupFactory
                    or row.resource_group_factory.factory is not post
                    or type(continuation) is not D55DevelopmentContinuation or continuation.owner is not factory
                    or continuation.identity()!=expected['continuation']
                    or factory.expected_post_identity(accepted,released)!=expected):
                raise ContractError('D5.5 post-submit Job escaped the authenticated original group continuation')
            continuation.verify(accepted,released);post.verify()
            return job
        from .d54_development_backend import D54DevelopmentFactory,D54DevelopmentContinuation
        if type(self.backend_factory) is D54DevelopmentFactory:
            from .harbor_integration import ArtifactJob
            from .d54_native_backend import D54Factory
            factory=self.backend_factory;factory.verify_job(self);expected=factory.expected_post_identity(accepted,released)
            job=self.post_submit_factory(accepted,released)
            if type(job) is not ArtifactJob:raise ContractError('D54 requires its exact original post ArtifactJob')
            row=job.registry.resolve(job.binding);post=row.backend_factory;identity=job.identity()
            if (type(post) is not D54Factory or type(post.continuation) is not D54DevelopmentContinuation
                    or post.continuation.owner is not factory or post.continuation.identity()!=expected['continuation']
                    or job.binding is not self.binding or job.accepted is not accepted or job.development is not released
                    or job.controls!=self.controls or identity['scope']!=self.scope or identity['backend_id']!=expected['backend_id']
                    or tuple(identity['selected_case_ids'])!=self.case_ids
                    or job.admission.data['not_before']!=self.authorization['not_before']
                    or job.admission.data['expires_at']!=self.authorization['expires_at']
                    or job.admission.data['invocation_sha256']!=expected['invocation_sha256']
                    or factory.expected_post_identity(accepted,released)!=expected):
                raise ContractError('D54 post Job escaped current original acceptance/release continuation')
            post.continuation.verify(accepted,released)
            return job
        from .d43_development import D43DevelopmentFactory,D43DevelopmentContinuation
        if type(self.backend_factory) is D43DevelopmentFactory:
            factory=self.backend_factory;factory.verify_job(self)
            expected=factory.expected_post_identity(accepted,released)
            job=self.post_submit_factory(accepted,released)
            from .d43_native_job import D43NativeJob
            if type(job) is not D43NativeJob:
                raise ContractError('D4.3 acceptance requires its exact native batch Job')
            identity=job.identity();continuation=job.continuation
            if (job.binding!=self.binding or job.profile.sha256!=self.profile.sha256
                    or job.accepted!=accepted or job.development!=released or job.controls!=self.controls
                    or identity['scope']!=self.scope or identity['backend_id']!=expected['backend_id']
                    or tuple(identity['selected_case_ids'])!=self.case_ids
                    or job.admission.data['not_before']!=self.authorization['not_before']
                    or job.admission.data['expires_at']!=self.authorization['expires_at']
                    or job.admission.data['invocation_sha256']!=expected['invocation_sha256']
                    or type(continuation) is not D43DevelopmentContinuation or continuation.owner is not factory
                    or continuation.identity()!=expected['continuation']
                    or factory.expected_post_identity(accepted,released)!=expected):
                raise ContractError('D4.3 post-submit Job escaped its authenticated original continuation')
            continuation.verify(accepted,released)
            return job
        from .d52_development import D52DevelopmentFactory,D52DevelopmentContinuation
        if type(self.backend_factory) is D52DevelopmentFactory:
            factory=self.backend_factory;factory.verify_job(self)
            expected=factory.expected_post_identity(accepted,released)
            job=self.post_submit_factory(accepted,released)
            from .d52_native_job import D52NativeJob
            if type(job) is not D52NativeJob:
                raise ContractError('D5.2 acceptance requires its exact native global Job')
            identity=job.identity();continuation=job.continuation
            if (job.binding!=self.binding or job.profile.sha256!=self.profile.sha256
                    or job.accepted!=accepted or job.development!=released or job.controls!=self.controls
                    or identity['scope']!=self.scope or identity['backend_id']!=expected['backend_id']
                    or tuple(identity['selected_case_ids'])!=self.case_ids
                    or job.admission.data['not_before']!=self.authorization['not_before']
                    or job.admission.data['expires_at']!=self.authorization['expires_at']
                    or job.admission.data['invocation_sha256']!=expected['invocation_sha256']
                    or type(continuation) is not D52DevelopmentContinuation or continuation.owner is not factory
                    or continuation.identity()!=expected['continuation']
                    or factory.expected_post_identity(accepted,released)!=expected):
                raise ContractError('D5.2 post-submit Job escaped its authenticated original continuation')
            continuation.verify(accepted,released)
            return job
        from .harbor_integration import ArtifactJob
        from .artifact_development_backend import ArtifactDevelopmentFactory
        typed=type(self.backend_factory) is ArtifactDevelopmentFactory
        expected=None
        if typed:
            self.backend_factory.verify_job(self)
            expected=self.backend_factory.expected_post_identity(accepted,released)
        job=self.post_submit_factory(accepted,released)
        if not isinstance(job,ArtifactJob):raise ContractError('Submission must connect to the existing ArtifactJob')
        identity=job.identity()
        if (job.binding.sha256!=self.binding.sha256 or job.accepted!=accepted or job.development!=released
                or job.controls!=self.controls or identity['scope']!=self.scope
                or identity['backend_id']!=(expected['backend_id'] if typed else self.post_backend_id)
                or tuple(identity['selected_case_ids'])!=self.case_ids
                or job.admission.data['not_before']<self.authorization['not_before']
                or job.admission.data['expires_at']>self.authorization['expires_at']):
            raise ContractError('Post-submit job escaped the original development authorization')
        if typed:
            if (self.backend_factory.expected_post_identity(accepted,released)!=expected
                    or job.admission.data['invocation_sha256']!=expected['invocation_sha256']):
                raise ContractError('Post-submit invocation differs from authenticated development continuation')
            registration=job.registry.resolve(self.binding)
            from .artifact_development_backend import ArtifactDevelopmentContinuation
            continuation=getattr(registration.backend_factory,'continuation',None)
            expected_type=ArtifactDevelopmentContinuation
            if self.binding.task_id in ('D5.1','D5.3'):
                from .d5_development import D5DevelopmentContinuation,verify_owner
                verify_owner(self.backend_factory)
                expected_type=D5DevelopmentContinuation
            from .artifact_development_backend import d43_case_profile
            if d43_case_profile(self.profile):
                from .d43_case_development import D43CaseContinuation, verify_factory
                verify_factory(self.backend_factory)
                expected_type = D43CaseContinuation
            if (type(continuation) is not expected_type
                    or continuation.owner is not self.backend_factory
                    or continuation.identity()!=expected['continuation']):
                raise ContractError('Post-submit backend lost its exact development owner and ledger')
            continuation.verify(accepted,released)
        return job


class RejectedSubmission(AcceptanceError):
    pass


class DevelopmentController:
    def __init__(self,job,backend,root,*,clock=time.monotonic,wall_clock=time.time):
        self.job,self.backend,self.root=job,backend,Path(root)
        self.clock,self.wall_clock=clock,wall_clock
        self.session=None;self.lock=asyncio.Lock();self.accepted_event=asyncio.Event()
        self.cleanup=None;self.state='prepared';self.events=[];self.failure=None

    def activate(self,allocation,*,_clock_anchor=None):
        if self.session is not None or self.state!='prepared':raise ContractError('Development clock cannot restart')
        # Diagnostic profiles may retain blockers; use a validated finite admission
        # shape only to select DevelopmentSession's diagnostic clock path.
        from .artifact_admission import ArtifactAdmission
        gate=ArtifactAdmission.create(binding=self.job.binding,profile=self.job.profile,controls=self.job.controls,
            backend_id=self.job.backend_id,scope=self.job.scope,authorization_ref=self.job.authorization['authorization_ref'],
            not_before=self.job.authorization['not_before'],expires_at=self.job.authorization['expires_at'],
            case_ids=self.job.case_ids,acknowledged_blockers=self.job.profile.blockers(),invocation_sha256=digest(self.job.identity()))
        self.session=DevelopmentSession(self.job.binding,self.job.profile,clock=self.clock,wall_clock=self.wall_clock,
            diagnostic_plan=gate,_clock_anchor=_clock_anchor)
        self.session.start_receipt['allocation']=allocation
        from .d43_development import D43DevelopmentBackend
        from .d52_development import D52DevelopmentBackend
        from .d55_development import D55DevelopmentBackend
        if type(self.backend) in (D43DevelopmentBackend,D52DevelopmentBackend,D55DevelopmentBackend):
            self.backend.bind_development_clock(self.session)
        from .artifact_development_backend import ArtifactDevelopmentBackend, d43_case_profile
        if type(self.backend) is ArtifactDevelopmentBackend and d43_case_profile(self.job.profile):
            from .d43_case_development import bind_development_clock
            bind_development_clock(self.backend, self.session)
        self.state='active'
        return ['Submission deadline UTC: '+self.session.start_receipt['deadline_utc'],*self.session.initial_notice]

    def remaining(self):
        if self.session is None:raise ContractError('Development has not activated')
        return self.session.deadline.remaining(now=self.clock())

    def _active(self):
        if self.state!='active' or self.failure is not None:raise ContractError('Development tools are closed')
        if self.remaining()<=0:raise TimeoutError('Original development deadline expired')

    def notices(self):
        if self.session is None:return []
        return self.session.notices()

    @tool_call
    async def call(self,name,arguments):
        if not isinstance(arguments,dict):raise RecoverableToolError('invalid_arguments')
        schemas={t['name']:t['inputSchema'] for t in TOOLS}
        if type(name) is not str or name not in schemas or set(arguments)!=set(schemas[name]['properties']):raise RecoverableToolError('invalid_arguments')
        self._active()
        if name=='get_time':return self._text(self.session.get_time())+[dict(type='text',text=n) for n in self.notices()]
        async with self.lock:
            self._active()
            try:
                async with asyncio.timeout(self.remaining()):
                    if name=='exec':
                        argv=arguments['argv'];seconds=arguments['seconds']
                        import math
                        if (not isinstance(argv,list) or not argv or any(not isinstance(x,str) or '\x00' in x for x in argv)
                                or sum(map(len,argv))>65536 or type(seconds) not in (int,float) or not math.isfinite(seconds) or seconds<=0):
                            raise RecoverableToolError('invalid_command')
                        result=await self.backend.execute(tuple(argv),min(seconds,self.remaining()))
                        self._active();canonical_bytes(result)
                        content=self._text(command_feedback(result))
                    elif name=='read_image':
                        path=arguments['path']
                        if not isinstance(path,str) or not path.startswith(('/public/','/work/')) or '..' in Path(path).parts or '\x00' in path:
                            raise RecoverableToolError('invalid_image_path')
                        from caesrbench.perception.png import MAX_IMAGE_BYTES,decode_rgb_png
                        data=await self.backend.read_image(path,MAX_IMAGE_BYTES,self.remaining())
                        if not isinstance(data,bytes) or len(data)>MAX_IMAGE_BYTES:raise ContractError('Image transfer exceeds protection')
                        try:decode_rgb_png(bytes(data))
                        except ValueError as exc:raise RecoverableToolError('unsupported_image') from exc
                        self._active()
                        from .image_preview import image_content
                        content=image_content(data)
                    else:content=await self._submit()
                notices=self.notices()
                self.events.append(dict(tool=name,status='returned',notices=notices))
                return content+[dict(type='text',text=n) for n in notices]
            except (RejectedSubmission,CandidateSubmissionError):
                if name!='submit' or self.state!='submitting':
                    self.failure='candidate_rejection_outside_stopped_submission'
                    raise
                try:
                    if self.remaining()<=0:raise TimeoutError('Original development deadline expired')
                    async with asyncio.timeout(self.remaining()):
                        resumed=await self.backend.resume_writers(self.remaining())
                    if resumed is not True or self.remaining()<=0:raise ContractError('Writer recovery unconfirmed')
                except BaseException:
                    self.failure='submission_writer_recovery_failed'
                    raise
                self.state='active';self.events.append(dict(tool=name,status='candidate_rejected'))
                return self._text(dict(accepted=False,reason='Task validator rejected submission; repair within the unchanged deadline.'))
            except RecoverableToolError:
                raise
            except BaseException as exc:
                record_failure(self,exc)
                raise

    @staticmethod
    def _text(value):return [dict(type='text',text=canonical_bytes(value).decode())]

    def _discard_rejected_snapshot(self,snapshot,error):
        # This path was reserved by this submission call, never supplied by a
        # candidate. Delete only before acceptance and while writers are paused.
        root=self.root.absolute();snapshot=snapshot.absolute()
        if (self.state!='submitting' or self.session.accepted is not None
                or snapshot.parent!=root or not snapshot.name.startswith('submission-')
                or not snapshot.name.removeprefix('submission-').isdigit()
                or any(p.is_symlink() for p in (root,*root.parents))
                or (root/'accepted').exists() or (root/'accepted').is_symlink()):
            raise ContractError('Rejected snapshot is not exclusively owned by this submission')
        # fd-relative rmtree refuses a substituted top-level symlink and does
        # not follow links in a structurally rejected candidate snapshot.
        if not shutil.rmtree.avoids_symlink_attacks:
            raise ContractError('Safe rejected snapshot removal is unavailable')
        fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            try:entry=os.stat(snapshot.name,dir_fd=fd,follow_symlinks=False)
            except FileNotFoundError:entry=None
            if entry is not None:
                if not stat.S_ISDIR(entry.st_mode):raise ContractError('Rejected snapshot root is not a directory')
                shutil.rmtree(snapshot.name,dir_fd=fd)
        finally:os.close(fd)
        self.events.append(dict(tool='submit',status='rejected_snapshot_removed',
            snapshot=snapshot.name,error_type=type(error).__name__,snapshot_existed=entry is not None))

    async def _submit(self):
        if await self.backend.stop_writers(self.remaining()) is not True:raise ContractError('Writers are not quiescent')
        self.state='submitting'
        snapshot=self.root/('submission-'+str(len(self.events)))
        if snapshot.exists() or snapshot.is_symlink():raise ContractError('Submission snapshot destination is already occupied')
        def validate(path):
            value=self.job.validator(path)
            from .adapters import ValidationResult
            if not isinstance(value,ValidationResult):raise ContractError('Task validator returned no ValidationResult')
            if not value.valid:raise RejectedSubmission('Task rejected snapshot')
            return value
        try:
            await self.backend.collect_submission(snapshot,self.job.controls.transfer,self.remaining())
            accepted=self.session.submit(snapshot,self.root/'accepted',writer_quiescence=lambda:True,
                validator=validate,max_bytes=self.job.max_bytes,max_entries=self.job.max_entries,protection=self.job.controls.transfer)
        except (RejectedSubmission,CandidateSubmissionError) as exc:
            self._discard_rejected_snapshot(snapshot,exc)
            raise
        from .artifact_development_backend import ArtifactDevelopmentBackend
        from .d43_development import D43DevelopmentBackend
        from .d52_development import D52DevelopmentBackend
        from .d55_development import D55DevelopmentBackend
        if type(self.backend) in (ArtifactDevelopmentBackend,D43DevelopmentBackend,D52DevelopmentBackend,D55DevelopmentBackend):
            self.backend.bind_accepted(accepted)
        self.state='accepted';self.accepted_event.set()
        return self._text(dict(accepted=True,receipt_sha256=accepted.receipt_sha256))

    async def close(self):
        if self.cleanup is not None:return self.cleanup
        self.state='closing'
        end=time.monotonic()+self.job.controls.cleanup_seconds
        try:
            async with asyncio.timeout(self.job.controls.cleanup_seconds):self.cleanup=await self.backend.close()
            if time.monotonic()>=end:raise TimeoutError('Development cleanup returned after its deadline')
            if not isinstance(self.cleanup,dict) or self.cleanup.get('cleanup_confirmed') is not True:
                self.cleanup=None;raise ContractError('Development cleanup is unconfirmed')
            self.state='closed'
            return self.cleanup
        except BaseException as exc:
            self.cleanup=None;self.cleanup_failure=type(exc).__name__
            record_failure(self,exc,phase='cleanup')
            raise
        finally:
            if self.session:self.session.closed=True

    def release(self):
        if self.state!='closed' or self.cleanup is None or self.session is None or self.session.accepted is None or self.failure:
            raise ContractError('No released accepted development artifact')
        self.session.accepted.verify()
        return ReleasedDevelopment(self.job.binding.sha256,self.session.accepted.receipt_sha256,self.cleanup)

    def receipt(self):
        return dict(schema='harbor-native-development-v1',binding_sha256=self.job.binding.sha256,
            profile_sha256=self.job.profile.sha256,state=self.state,failure_type=self.failure,
            first_failure=getattr(self,'first_failure',None),cleanup_failure=getattr(self,'cleanup_failure',None),
            start=None if self.session is None else self.session.start_receipt,
            accepted_receipt_sha256=None if self.session is None or self.session.accepted is None else self.session.accepted.receipt_sha256,
            events=self.events,cleanup=self.cleanup,qualified=False)
