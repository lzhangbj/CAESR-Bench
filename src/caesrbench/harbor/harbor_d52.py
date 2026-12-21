"""Real Harbor 0.25.0 Trial for the typed D5.2 native global diagnostic Job."""
import importlib.util
from pathlib import Path

from .d52_native_job import D52NativeJob
from .schema import ContractError,canonical_bytes,digest
from .verification import installation_verification
from .harbor_entry import (ArtifactControlEnvironment,BaseAgent,BaseEnvironment,BaseVerifier,
    TaskConfig,TrialConfig,Trial,VerifierResult,require_harbor,load_job,
    _json,_read,claim_approval,verify_claim,check_approval)


class D52AcceptedAgent(BaseAgent):
    @staticmethod
    def name():return 'caesrbench-d52-existing-accepted-controller'
    def version(self):return '1'
    async def setup(self,environment):
        if type(environment) is not D52ControlEnvironment:raise ContractError('Exact D5.2 controller required')
    async def run(self,instruction,environment,context):environment.recheck()


class D52ControlEnvironment(ArtifactControlEnvironment):
    def __init__(self,*args,launch,approval,claim,admission_claim,run_directory,supervision=None,**kwargs):
        task=kwargs.get('task_env_config') or (args[4] if len(args)>4 else None)
        if task is None or task.env or kwargs.get('persistent_env') or kwargs.get('mounts'):
            raise ContractError('D5.2 controller accepts no injected environment or mounts')
        self.job,self.identity=load_job(**launch)
        if type(self.job) is not D52NativeJob:raise ContractError('Stable installed D52NativeJob required')
        self.approval=_json(_read(approval)[0]);self.claim,self.admission_claim=claim,admission_claim
        self.run_directory=Path(run_directory).absolute();self.supervision=supervision
        self._launch,self._started=launch,False;self.recheck()
        BaseEnvironment.__init__(self,*args,**kwargs)
        if self.trial_paths.trial_dir.absolute()!=self.run_directory/'trials/d52':
            raise ContractError('D5.2 Trial differs from exact durable claims')
    @staticmethod
    def type():return 'caesrbench-d52-native-controller'
    def recheck(self):
        from .d52_native_supervisor import verify_worker
        if (type(self.job) is not D52NativeJob or self.identity.get('schema')!='harbor-d52-native-launch-v1'
                or self.identity.get('allow_models') is not False):raise ContractError('Exact D5.2 native launch required')
        check_approval(self.approval,self.identity)
        verify_claim(self.claim,self.approval,self.identity,self.run_directory)
        verify_worker(self.run_directory,self.supervision,identity=self.identity,job=self.job,approval=self.approval,claim=self.claim)
        identity,approval=self.job.admission_claim()
        check_approval(approval,identity);verify_claim(self.admission_claim,approval,identity,self.run_directory)
        if self.job.identity()!=self.identity['job']:raise ContractError('D5.2 Job identity drift')
        _read(self._launch['config'],self.identity['config_sha256'])
        spec=importlib.util.find_spec(self.identity['provider'].split(':')[0])
        if spec is None or not spec.origin:raise ContractError('D5.2 pinned provider unavailable')
        _read(spec.origin,self.identity['provider_sha256'])


class D52Verifier(BaseVerifier):
    async def verify(self):
        environment=self.environment
        if type(environment) is not D52ControlEnvironment:raise ContractError('D5.2 verifier requires exact controller')
        environment.recheck()
        report=await environment.job.run(directory=self.trial_paths.verifier_dir/'d52',
            launch_check=environment.recheck,supervision_root=environment.run_directory)
        if (report.get('cleanup_confirmed') is not True or report.get('primary_score') is not None
                or report.get('scope')!='cluster_diagnostic' or report.get('production_transport') is not True
                or report.get('qualification_passed') is not False or report.get('allow_models') is not False):
            raise ContractError('D5.2 diagnostic incomplete or report scope changed')
        environment.d52_result=report
        return VerifierResult(rewards={})


async def run_trial(*,launch,approval,destination,_supervision=None,_claim=None):
    require_harbor();job,identity=load_job(**launch)
    if type(job) is not D52NativeJob or identity.get('allow_models') is not False:
        raise ContractError('Exact fixed-candidate D5.2 native Job required')
    # One fixed installed binding spans startup, agent rechecks and verifier.
    # Mutable outputs are never in this context; every new Trial hashes afresh.
    with installation_verification(job.binding,job.package_root):
        destination=Path(destination).absolute()
        if any(p.is_symlink() for p in (destination,*destination.parents)):
            raise ContractError('D5.2 native launch requires an unlinked controller root')
        value=_json(_read(approval)[0]);check_approval(value,identity)
        from .d52_native_supervisor import verify_worker,scope_for
        verify_worker(destination,_supervision,identity=identity,job=job,approval=value,claim=_claim)
        inner_identity,inner_approval=job.admission_claim();check_approval(inner_approval,inner_identity)
        admission_claim=claim_approval(inner_approval,inner_identity,destination)
        _,_,_,seconds=scope_for(job,destination)
        config=TaskConfig.model_validate(dict(metadata=dict(caesrbench_d52_native=True,primary_score_allowed=False,
            launch_sha256=digest(identity)),agent=dict(timeout_sec=60),verifier=dict(timeout_sec=seconds),
            environment=dict(cpus=1,memory_mb=128,storage_mb=64,gpus=0,network_mode='no-network',build_timeout_sec=60)))
        task=destination/'task';(task/'environment').mkdir(parents=True);(task/'tests').mkdir()
        (task/'instruction.md').write_text('Consume the exact existing accepted D5.2 global diagnostic; no model.\n')
        (task/'task.toml').write_text(config.model_dump_toml())
        (task/'tests/test.sh').write_text('#!/bin/sh\necho "Explicit D52Verifier required" >&2\nexit 78\n')
        (destination/'launch.json').write_bytes(canonical_bytes(identity))
        (destination/'claims.json').write_bytes(canonical_bytes(dict(launch=_claim,admission=admission_claim)))
        prefix='caesrbench.harbor.harbor_d52:'
        trial=await Trial.create(TrialConfig.model_validate(dict(task=dict(path=str(task)),
            trials_dir=str(destination/'trials'),trial_name='d52',agent=dict(import_path=prefix+'D52AcceptedAgent'),
            environment=dict(import_path=prefix+'D52ControlEnvironment',kwargs=dict(launch=launch,
                approval=str(Path(approval).absolute()),claim=_claim,admission_claim=admission_claim,
                run_directory=str(destination),supervision=_supervision)),verifier=dict(import_path=prefix+'D52Verifier'))))
        result=await trial.run()
        if result.exception_info is not None:raise ContractError('D5.2 Harbor Trial failed; inspect private result.json')
        return result
