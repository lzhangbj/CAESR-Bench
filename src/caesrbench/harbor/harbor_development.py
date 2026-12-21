"""Actual Harbor Trial development agent/environment/verifier integration.

Providers return DevelopmentJob through the same source-pinned harbor_entry.
Native development requires an exact typed resource factory and independent
ownership supervisor before any Pod/model call.
"""
from pathlib import Path
import asyncio

from .development_run import DevelopmentJob,DevelopmentController
from .harbor_bridge import require_harbor
from .harbor_entry import load_job,check_approval,verify_claim,_read,_json,claim_approval
from .pipeline import prepare_backend
from .schema import ContractError,canonical_bytes,digest

require_harbor()
from harbor.agents.base import BaseAgent
from harbor.environments.base import BaseEnvironment
from harbor.environments.capabilities import EnvironmentCapabilities
from harbor.models.task.config import TaskConfig
from harbor.models.trial.config import TrialConfig
from harbor.models.verifier.result import VerifierResult
from harbor.trial.trial import Trial
from harbor.verifier.base import BaseVerifier


class NativeDevelopmentAgent(BaseAgent):
    @staticmethod
    def name():return 'caesrbench-native-development'
    def version(self):return '1'
    async def setup(self,environment):
        if not isinstance(environment,DevelopmentEnvironment):raise ContractError('Development environment required')
        harness=environment.job.harness
        self._native_model_info=(harness.model,harness.route)
    def to_agent_info(self):
        info=super().to_agent_info()
        native=getattr(self,'_native_model_info',None)
        if native is not None:
            from harbor.models.trial.result import ModelInfo
            model,route=native
            provider='anthropic' if route in ('claude','claude-local') else ('openai' if route=='codex' else route)
            info.model_info=ModelInfo(name=model,provider=provider)
        return info
    async def run(self,instruction,environment,context):
        c=environment.controller
        from .d54_development_controller import D54DevelopmentController,mark_run_entry
        from .d54_shell_controller import D54ShellDevelopmentController
        d54=type(c) in (D54DevelopmentController,D54ShellDevelopmentController)
        if not d54:
            prepare_pod=getattr(environment.job.harness,'prepare_pod',None)
            if prepare_pod is not None:
                # In-Pod harness only: guest CLI/egress setup before the clock starts.
                try:
                    environment.recheck()
                    prepared=await prepare_pod(c)
                    (environment.root/'pod-harness-prepare.json').write_bytes(canonical_bytes(prepared)+b'\n')
                except BaseException as exc:
                    from .tool_errors import record_failure
                    record_failure(c,exc,phase='harness')
                    try:await c.close()
                    finally:(environment.root/'development.json').write_bytes(canonical_bytes(c.receipt())+b'\n')
                    raise
            environment.recheck();initial=c.activate(environment.allocation)
        try:
            if d54:
                mark_run_entry(c)
                environment.recheck();initial=c.activate(environment.allocation)
            async with asyncio.timeout(c.remaining()):
                if d54:await c.prepare_harness()
                await environment.job.harness.run(c,instruction,environment.root/'native',initial)
            if not c.accepted_event.is_set() or c.failure:raise ContractError('Native development did not explicitly submit')
        except BaseException as exc:
            from .tool_errors import record_failure
            record_failure(c,exc,phase='harness')
            raise
        finally:
            try:await c.close()
            finally:
                from .native_usage import apply_context
                apply_context(context,getattr(environment.job.harness,'last_receipt',None))
                (environment.root/'development.json').write_bytes(canonical_bytes(c.receipt())+b'\n')
        environment.released=c.release()
        environment.post_job=environment.job.artifact_job(c.session.accepted,environment.released)
        (environment.root/'post-submit-identity.json').write_bytes(canonical_bytes(environment.post_job.identity())+b'\n')


class DevelopmentEnvironment(BaseEnvironment):
    def __init__(self,*args,launch,approval,claim,run_directory,supervision=None,**kwargs):
        task=kwargs.get('task_env_config') or (args[4] if len(args)>4 else None)
        if task is None or task.env or kwargs.get('persistent_env') or kwargs.get('mounts'):
            raise ContractError('Native controller accepts no guest credentials or mounts')
        self.job,self.identity=load_job(**launch)
        if not isinstance(self.job,DevelopmentJob):raise ContractError('Explicit development provider required')
        self.launch,self.approval,self.claim=launch,_json(_read(approval)[0]),claim
        self.root=Path(run_directory);self.controller=None;self.post_job=None;self.supervision=supervision
        self.recheck()
        if self.job.launch_gate is not None:self.job.launch_gate.arm(self.recheck)
        super().__init__(*args,**kwargs)
        if self.trial_paths.trial_dir.absolute()!=self.root.absolute()/'trials/development':raise ContractError('Development trial path differs')
    def recheck(self):
        check_approval(self.approval,self.identity);verify_claim(self.claim,self.approval,self.identity,self.root)
        from .d54_development_backend import D54DevelopmentFactory
        if type(self.job) is DevelopmentJob and type(self.job.backend_factory) is D54DevelopmentFactory:
            from .d54_development_verification import verified_job
            from .d54_development_supervisor import verify_worker
            with verified_job(self.job) as current:
                if current.identity != self.identity['job']:raise ContractError('Development job changed')
                if self.job.scope=='cluster_diagnostic' or self.supervision is not None:
                    verify_worker(self.root,self.supervision,identity=self.identity,job=self.job,
                        approval=self.approval,claim=self.claim,_verified=current)
                    if self.job.backend_factory.directory!=self.root.absolute()/'development-backend':
                        raise ContractError('Development backend differs from supervised ownership path')
                _read(self.launch['config'],self.identity['config_sha256'])
                import importlib.util
                spec=importlib.util.find_spec(self.identity['provider'].split(':')[0]);_read(spec.origin,self.identity['provider_sha256'])
            return
        else:
            from .d55_development import D55DevelopmentFactory
            supervised=self.job.scope=='cluster_diagnostic' or self.supervision is not None
            if (type(self.job) is DevelopmentJob and type(self.job.backend_factory) is D55DevelopmentFactory
                    and supervised):
                # This exact verifier performs a fresh job.check and immediately
                # compares it with this launch identity before scope/owner proof.
                # No result survives this synchronous recheck or any await.
                from .d55_development_supervisor import verify_worker
                verify_worker(self.root,self.supervision,identity=self.identity,job=self.job,approval=self.approval,claim=self.claim)
            else:
                if self.job.check()!=self.identity['job']:raise ContractError('Development job changed')
                if supervised:
                    from .harbor_supervisor import verify_worker
                    verify_worker(self.root,self.supervision,identity=self.identity,job=self.job,approval=self.approval,claim=self.claim)
            if supervised:
                if self.job.backend_factory.directory!=self.root.absolute()/'development-backend':
                    raise ContractError('Development backend differs from supervised ownership path')
        _read(self.launch['config'],self.identity['config_sha256'])
        import importlib.util
        spec=importlib.util.find_spec(self.identity['provider'].split(':')[0]);_read(spec.origin,self.identity['provider_sha256'])
    @staticmethod
    def type():return 'caesrbench-development-controller'
    @property
    def capabilities(self):return EnvironmentCapabilities(disable_internet=True)
    def _validate_definition(self):
        if not self.environment_dir.is_dir():raise ContractError('Missing development environment definition')
    async def start(self,force_build=False):
        if self.controller is not None:raise ContractError('Development backend cannot restart')
        self.recheck();backend=self.job.backend_factory()
        if hasattr(backend,'set_allocation_check'):backend.set_allocation_check(self.recheck)
        from .d54_development_backend import D54DevelopmentFactory
        if type(self.job.backend_factory) is D54DevelopmentFactory:
            from .d54_development_controller import D54DevelopmentController
            from .d54_shell_controller import D54ShellDevelopmentController,CONTRACT as SHELL_CONTRACT
            cls=D54ShellDevelopmentController if backend.factory.interface==SHELL_CONTRACT else D54DevelopmentController
            self.controller=cls(self.job,backend,self.root)
        else:
            self.controller=DevelopmentController(self.job,backend,self.root)
        try:
            self.allocation=await prepare_backend(backend,self.job.controls,diagnostic=True)
            self.recheck()
        except BaseException:
            await self.controller.close();raise
    async def stop(self,delete=True):
        if not delete:raise ContractError('Development resource retention is not allowed')
        if self.controller is not None:await self.controller.close()
    async def exec(self,command,**kwargs):raise ContractError('Use the admitted task-tool MCP; controller has no shell')
    async def ensure_dirs(self,dirs,*,chmod=True):return None
    async def empty_dirs(self,dirs,*,chmod=True):return None
    async def is_dir(self,path,user=None):return False
    async def is_file(self,path,user=None):return False
    async def upload_file(self,source_path,target_path):raise ContractError('No arbitrary controller upload')
    async def download_file(self,source_path,target_path):raise ContractError('No arbitrary controller download')
    async def upload_dir(self,source_dir,target_dir):
        if Path(source_dir).resolve()!=self.trial_paths.agent_dir.resolve():raise ContractError('Only Harbor agent logs bookkeeping is allowed')
    async def download_dir(self,source_dir,target_dir):raise ContractError('No arbitrary controller download')


_DEVELOPMENT_RECHECK = DevelopmentEnvironment.recheck


def _same_d54_development_check(backend):
    """Deduplicate only the exact current synchronous D54 environment gate."""
    from types import MethodType
    from .d54_development_backend import D54DevelopmentBackend,D54DevelopmentFactory
    from .d54_development_controller import D54DevelopmentController
    from .harbor_integration import EntryLaunchGate
    if type(backend) is not D54DevelopmentBackend or type(backend.factory) is not D54DevelopmentFactory:
        return False
    f=backend.factory;guard=backend.guard;gate=f.launch_check
    if (f.backend is not backend or f.created is not True or backend.state!='allocating'
            or type(guard) is not MethodType or type(gate) is not EntryLaunchGate
            or DevelopmentEnvironment.recheck is not _DEVELOPMENT_RECHECK):return False
    env=guard.__self__;callback=gate._check
    from .d54_shell_controller import D54ShellDevelopmentController,CONTRACT as SHELL_CONTRACT
    cls=D54ShellDevelopmentController if f.interface==SHELL_CONTRACT else D54DevelopmentController
    if (type(env) is not DevelopmentEnvironment or type(env.job) is not DevelopmentJob
            or type(env.controller) is not cls or env.post_job is not None
            or env.job.backend_factory is not f or env.job.binding is not f.binding
            or env.job.launch_gate is not gate or env.controller.job is not env.job
            or env.controller.backend is not backend or backend._job is not env.job):return False
    return (guard.__func__ is _DEVELOPMENT_RECHECK and type(callback) is MethodType
            and callback.__self__ is env and callback.__func__ is _DEVELOPMENT_RECHECK
            and type(env.recheck) is MethodType and env.recheck.__self__ is env
            and env.recheck.__func__ is _DEVELOPMENT_RECHECK)


def _same_d5_entry_check(env, original):
    """Only the exact entry callback already performs this environment's check."""
    from types import MethodType
    from .artifact_development_backend import ArtifactDevelopmentFactory
    from .harbor_integration import ArtifactJob, EntryLaunchGate
    if (type(env) is not DevelopmentEnvironment or type(env.job) is not DevelopmentJob
            or type(env.post_job) is not ArtifactJob
            or type(env.job.backend_factory) is not ArtifactDevelopmentFactory
            or env.job.binding.task_id not in ('D5.1', 'D5.3')
            or env.job.binding is not env.job.backend_factory.binding
            or env.post_job.binding is not env.job.binding
            or type(original) is not EntryLaunchGate
            or env.job.launch_gate is not original
            or env.job.backend_factory.launch_check is not original
            or DevelopmentEnvironment.recheck is not _DEVELOPMENT_RECHECK):
        return False
    callback = original._check
    return (type(callback) is MethodType and callback.__self__ is env
            and callback.__func__ is _DEVELOPMENT_RECHECK
            and type(env.recheck) is MethodType
            and env.recheck.__self__ is env and env.recheck.__func__ is _DEVELOPMENT_RECHECK)


def _same_d55_development_check(backend):
    """One synchronous D55 development gate already invokes this exact guard."""
    from types import MethodType
    from .d55_development import D55DevelopmentBackend, D55DevelopmentFactory
    from .harbor_integration import EntryLaunchGate
    if (type(backend) is not D55DevelopmentBackend
            or type(backend.factory) is not D55DevelopmentFactory
            or backend.state != 'allocating'
            or backend.factory.backend is not backend
            or backend.factory.created is not True
            or type(backend.guard) is not MethodType
            or type(backend.factory.launch_check) is not EntryLaunchGate):
        return False
    env=backend.guard.__self__;factory=backend.factory;gate=factory.launch_check
    if (type(env) is not DevelopmentEnvironment
            or type(env.job) is not DevelopmentJob
            or type(env.controller) is not DevelopmentController
            or env.controller.backend is not backend or env.controller.job is not env.job
            or env.job.backend_factory is not factory
            or env.job.binding is not factory.binding or env.job.binding.task_id != 'D5.5'
            or env.job.launch_gate is not gate or env.post_job is not None
            or DevelopmentEnvironment.recheck is not _DEVELOPMENT_RECHECK
            or backend.guard.__func__ is not _DEVELOPMENT_RECHECK):
        return False
    callback=gate._check
    return (type(callback) is MethodType and callback.__self__ is env
            and callback.__func__ is _DEVELOPMENT_RECHECK
            and type(env.recheck) is MethodType and env.recheck.__self__ is env
            and env.recheck.__func__ is _DEVELOPMENT_RECHECK)


def _same_d55_entry_check(env, original):
    """The exact D55 gate already calls this same environment synchronously."""
    from types import MethodType
    from .d55_development import D55DevelopmentFactory, D55DevelopmentContinuation
    from .d55_native_backend import D55Factory
    from .harbor_integration import ArtifactJob, EntryLaunchGate
    if (type(env) is not DevelopmentEnvironment or type(env.job) is not DevelopmentJob
            or type(env.post_job) is not ArtifactJob
            or type(env.job.backend_factory) is not D55DevelopmentFactory
            or env.job.binding.task_id != 'D5.5'
            or env.job.binding is not env.job.backend_factory.binding
            or env.post_job.binding is not env.job.binding
            or type(original) is not EntryLaunchGate
            or env.job.launch_gate is not original
            or env.post_job.launch_gate is not original
            or env.job.backend_factory.launch_check is not original
            or DevelopmentEnvironment.recheck is not _DEVELOPMENT_RECHECK):
        return False
    factory=env.post_job.registry.resolve(env.job.binding).backend_factory
    if (type(factory) is not D55Factory or factory.binding is not env.job.binding
            or factory.launch_check is not original
            or type(factory.continuation) is not D55DevelopmentContinuation
            or factory.continuation.owner is not env.job.backend_factory):
        return False
    callback=original._check
    return (type(callback) is MethodType and callback.__self__ is env
            and callback.__func__ is _DEVELOPMENT_RECHECK
            and type(env.recheck) is MethodType
            and env.recheck.__self__ is env and env.recheck.__func__ is _DEVELOPMENT_RECHECK)


async def _authorize_post_allocation(env, original):
    # No witness survives this call. The exact synchronous gate executes all
    # live approval/claim/worker/job checks once at this authorization point.
    if _same_d5_entry_check(env, original) or _same_d55_entry_check(env, original):
        return original() is True
    env.recheck()
    if original is not None:
        import inspect
        result = original()
        if inspect.isawaitable(result):result = await result
        if result is not True:return False
    return True


class DevelopmentVerifier(BaseVerifier):
    async def verify(self):
        from dataclasses import replace
        from .artifact import ArtifactRegistry,evaluate_artifact
        env=self.environment
        if not isinstance(env,DevelopmentEnvironment) or env.post_job is None:raise ContractError('No released explicit submission')
        env.recheck();job=env.post_job;env.controller.release()
        from .d43_native_job import D43NativeJob
        from .d43_development import D43DevelopmentFactory
        if type(job) is D43NativeJob:
            if type(env.job.backend_factory) is not D43DevelopmentFactory or job.continuation.owner is not env.job.backend_factory:
                raise ContractError('D4.3 verifier requires the genuine current development owner')
            result=await job.run(directory=self.trial_paths.verifier_dir/'artifact',launch_check=env.recheck,supervision_root=env.root)
            if (result.get('cleanup_confirmed') is not True or result.get('production_transport') is not True
                    or result.get('primary_score') is not None or result.get('qualification_passed') is not False
                    or result.get('allow_models') is not False or result.get('case_ids')!=list(env.job.case_ids)
                    or set(result.get('task_results',{}))!=set(env.job.case_ids)
                    or result.get('development_provenance')!=job.continuation.identity()):
                raise ContractError('D4.3 original batch continuation incomplete')
            return VerifierResult(rewards={})
        from .d52_native_job import D52NativeJob
        from .d52_development import D52DevelopmentFactory
        if type(job) is D52NativeJob:
            if type(env.job.backend_factory) is not D52DevelopmentFactory or job.continuation.owner is not env.job.backend_factory:
                raise ContractError('D5.2 verifier requires the genuine current development owner')
            result=await job.run(directory=self.trial_paths.verifier_dir/'artifact',launch_check=env.recheck,supervision_root=env.root)
            if (result.get('cleanup_confirmed') is not True or result.get('production_transport') is not True
                    or result.get('primary_score') is not None or result.get('qualification_passed') is not False
                    or result.get('allow_models') is not False or result.get('case_ids')!=list(env.job.case_ids)
                    or type(result.get('task_result')) is not dict
                    or result.get('development_provenance')!=job.continuation.identity()):
                raise ContractError('D5.2 original batch continuation incomplete')
            return VerifierResult(rewards={})
        from .d55_development import D55DevelopmentFactory,D55DevelopmentContinuation
        if type(env.job.backend_factory) is D55DevelopmentFactory:
            continuation=job.registry.resolve(job.binding).backend_factory.continuation
            if type(continuation) is not D55DevelopmentContinuation or continuation.owner is not env.job.backend_factory:
                raise ContractError('D5.5 verifier requires the genuine current development owner')
            await continuation.authorize_post(job,env.root)
        from .d54_development_backend import D54DevelopmentFactory
        if type(env.job.backend_factory) is D54DevelopmentFactory:
            await env.job.backend_factory.prepare_post_owner(job)
        registration=job.registry.resolve(job.binding)
        original=registration.allocation_authorizer
        async def authorize():
            return await _authorize_post_allocation(env, original)
        registry=ArtifactRegistry();registry.register(replace(registration,allocation_authorizer=authorize))
        result=await evaluate_artifact(registry=registry,binding=job.binding,package_root=job.package_root,
            accepted=job.accepted,development=job.development,controls=job.controls,admission=job.admission,
            destination=self.trial_paths.verifier_dir/'artifact',case_chain_slots=job.case_chain_slots)
        data=result.result.data
        observed=[c['case_id'] for c in data['cases']]
        if (len(observed)!=len(job.admission.selected_case_ids) or set(observed)!=set(job.admission.selected_case_ids)
                or not data['cleanup_confirmed'] or any(c['status'] in ('infrastructure_error','cancelled','incomplete') for c in data['cases'])):
            raise ContractError('Post-development artifact verification incomplete')
        return VerifierResult(rewards={})


async def run_trial(*,launch,approval,destination,_supervision=None,_claim=None):
    job,_=load_job(**launch)
    if not isinstance(job,DevelopmentJob):
        raise ContractError('Explicit development provider required')
    from .verification import installation_verification
    # Only immutable installation members participate. Each Trial starts fresh;
    # submissions, release receipts and outputs retain independent byte checks.
    with installation_verification(job.binding,job.package_root):
        return await _run_development_trial(launch=launch,approval=approval,destination=destination,
            _supervision=_supervision,_claim=_claim)


async def _run_development_trial(*,launch,approval,destination,_supervision=None,_claim=None):
    destination=Path(destination).absolute()
    if (destination.exists() and _supervision is None) or any(p.is_symlink() for p in (destination,*destination.parents)):raise ContractError('Fresh trusted run directory required')
    job,identity=load_job(**launch);job.check()
    value=_json(_read(approval)[0]);check_approval(value,identity)
    if job.scope=='cluster_diagnostic' or _supervision is not None:
        from .harbor_supervisor import verify_worker
        verify_worker(destination,_supervision,identity=identity,job=job,approval=value,claim=_claim)
        claim=_claim
    else:
        if _claim is not None:raise ContractError('External claims require the independent supervisor')
        claim=claim_approval(value,identity,destination)
    controls=job.controls
    post=[s for s in job.profile.stages if s.data['kind']!='development' and s.data['active_seconds'] is not None]
    seconds=120+sum(s.data['active_seconds'] for s in post)*len(job.case_ids)+len(post)*len(job.case_ids)*(controls.allocation_seconds+controls.setup_seconds+controls.transfer_seconds+controls.cleanup_seconds)
    if job.binding.task_id=='D6.5':
        from .d65_native_budget import extra_seconds
        seconds+=extra_seconds(job)
    from .d54_development_backend import D54DevelopmentFactory
    d54=type(job.backend_factory) is D54DevelopmentFactory
    if d54:
        from .d54_development_budget import verifier_seconds
        seconds=verifier_seconds(job.backend_factory)
    config=TaskConfig.model_validate(dict(metadata=dict(caesrbench_native_development=True,primary_score_allowed=False,launch_sha256=digest(identity)),
        agent=dict(timeout_sec=job.development_seconds+controls.cleanup_seconds+30),verifier=dict(timeout_sec=seconds),
        environment=dict(cpus=1,memory_mb=128,storage_mb=64,gpus=0,network_mode='no-network',build_timeout_sec=controls.allocation_seconds+controls.setup_seconds+30)))
    task=destination/'task';(task/'environment').mkdir(parents=True);(task/'tests').mkdir()
    (task/'task.toml').write_text(config.model_dump_toml())
    if d54:
        job.backend_factory.instruction.verify(job.backend_factory.public)
        (task/'instruction.md').write_text(job.backend_factory.instruction.text)
    else:
        (task/'instruction.md').write_text('Read /public/TASK.md with the remote exec tool. Work only in the isolated task environment. '
            'Use read_image for public/workspace PNGs. Finish with explicit submit; prose is not submission.\n')
    (task/'tests/test.sh').write_text('#!/bin/sh\nexit 78\n')
    (destination/'launch.json').write_bytes(canonical_bytes(identity)+b'\n')
    prefix='caesrbench.harbor.harbor_development:'
    trial=await Trial.create(TrialConfig.model_validate(dict(task=dict(path=str(task)),trials_dir=str(destination/'trials'),trial_name='development',
        agent=dict(import_path=prefix+'NativeDevelopmentAgent'),environment=dict(import_path=prefix+'DevelopmentEnvironment',kwargs=dict(
            launch=launch,approval=str(Path(approval).absolute()),claim=claim,run_directory=str(destination),supervision=_supervision)),
        verifier=dict(import_path=prefix+'DevelopmentVerifier'))))
    result=await trial.run()
    if result.exception_info is not None:raise ContractError('Harbor development trial failed; inspect private result.json')
    return result
