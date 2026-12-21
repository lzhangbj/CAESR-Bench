"""Actual Harbor Trial for the separately admitted and supervised native C3 agent."""
from __future__ import annotations

import importlib.util
from pathlib import Path

from .c3_agent_job import NativeC3AgentJob
from .schema import ContractError,canonical_bytes,digest
from .harbor_entry import (ArtifactControlEnvironment,BaseAgent,BaseEnvironment,BaseVerifier,
    TaskConfig,TrialConfig,Trial,VerifierResult,require_harbor,load_job,_json,_read,
    claim_approval,verify_claim,check_approval)


class C3NativeAgent(BaseAgent):
    @staticmethod
    def name():return 'caesrbench-c3-native-agent-controller'
    def version(self):return '1'
    async def setup(self,environment):
        if type(environment) is not C3AgentEnvironment:raise ContractError('Exact native agent environment required')
    async def run(self,instruction,environment,context):environment.recheck()


class C3AgentEnvironment(ArtifactControlEnvironment):
    def __init__(self,*args,launch,approval,claim,admission_claim,run_directory,supervision,**kwargs):
        task=kwargs.get('task_env_config') or (args[4] if len(args)>4 else None)
        if task is None or task.env or kwargs.get('persistent_env') or kwargs.get('mounts'):
            raise ContractError('Native agent controller accepts no injected environment or mounts')
        self.job,self.identity=load_job(**launch)
        self.approval=_json(_read(approval)[0]);self.claim=claim;self.admission_claim=admission_claim
        self.run_directory=Path(run_directory).absolute();self.supervision=supervision
        self._launch,self._started=launch,False;self.recheck()
        BaseEnvironment.__init__(self,*args,**kwargs)
        if self.trial_paths.trial_dir.absolute()!=self.run_directory/'trials/c3-agent':
            raise ContractError('Native C3 agent Trial differs from its exact durable claim')
    @staticmethod
    def type():return 'caesrbench-c3-native-agent-controller'
    def recheck(self):
        if (type(self.job) is not NativeC3AgentJob or self.identity.get('schema')!='harbor-c3-agent-native-launch-v1'
                or self.identity.get('allow_models') is not True):
            raise ContractError('Separately admitted exact native C3 model route required')
        check_approval(self.approval,self.identity)
        verify_claim(self.claim,self.approval,self.identity,self.run_directory)
        from .c3_agent_supervisor import verify_worker
        verify_worker(self.run_directory,self.supervision,identity=self.identity,job=self.job,
            approval=self.approval,claim=self.claim)
        inner,approval=self.job.admission_claim();check_approval(approval,inner)
        verify_claim(self.admission_claim,approval,inner,self.run_directory)
        if self.job.identity()!=self.identity['job']:raise ContractError('Native agent identity changed')
        _read(self._launch['config'],self.identity['config_sha256'])
        spec=importlib.util.find_spec(self.identity['provider'].split(':')[0])
        if spec is None or not spec.origin:raise ContractError('Native agent provider unavailable')
        _read(spec.origin,self.identity['provider_sha256'])


class C3AgentVerifier(BaseVerifier):
    async def verify(self):
        environment=self.environment
        if type(environment) is not C3AgentEnvironment:raise ContractError('Exact native C3 agent environment required')
        environment.recheck()
        report=await environment.job.run(directory=self.trial_paths.verifier_dir/'c3-agent',launch_check=environment.recheck)
        if (report.get('schema')!='harbor-c3-agent-result-v1' or report.get('cleanup_confirmed') is not True
                or report.get('primary_score') is not None or report.get('qualification_passed') is not False
                or report.get('production_transport') is not True or report.get('allow_models') is not True
                or report.get('scope')!='cluster_diagnostic'):
            raise ContractError('Native agent result incomplete or scope changed')
        environment.c3_result=report
        return VerifierResult(rewards={})


async def run_trial(*,launch,approval,destination,_supervision=None,_claim=None):
    require_harbor();job,identity=load_job(**launch)
    if type(job) is not NativeC3AgentJob or identity.get('allow_models') is not True:
        raise ContractError('Exact separately admitted native C3 agent Job required')
    from .c3_agent_supervisor import verify_worker,scope_for
    destination=Path(destination).absolute();value=_json(_read(approval)[0]);check_approval(value,identity)
    verify_worker(destination,_supervision,identity=identity,job=job,approval=value,claim=_claim)
    inner,inner_approval=job.admission_claim();check_approval(inner_approval,inner)
    admission_claim=claim_approval(inner_approval,inner,destination)
    _,_,_,seconds=scope_for(job,destination)
    config=TaskConfig.model_validate(dict(metadata=dict(caesrbench_c3_native_agent=True,primary_score_allowed=False,
        launch_sha256=digest(identity)),agent=dict(timeout_sec=60),verifier=dict(timeout_sec=seconds),
        environment=dict(cpus=1,memory_mb=128,storage_mb=64,gpus=0,network_mode='no-network',build_timeout_sec=60)))
    task=destination/'task';(task/'environment').mkdir(parents=True);(task/'tests').mkdir()
    (task/'instruction.md').write_text('Run the separately admitted native C3 agent Job under its independent parent.\n')
    (task/'task.toml').write_text(config.model_dump_toml())
    (task/'tests/test.sh').write_text('#!/bin/sh\necho "Explicit C3AgentVerifier required" >&2\nexit 78\n')
    (destination/'launch.json').write_bytes(canonical_bytes(identity))
    (destination/'claims.json').write_bytes(canonical_bytes(dict(launch=_claim,admission=admission_claim)))
    prefix='caesrbench.harbor.harbor_c3_agent:'
    trial=await Trial.create(TrialConfig.model_validate(dict(task=dict(path=str(task)),trials_dir=str(destination/'trials'),
        trial_name='c3-agent',agent=dict(import_path=prefix+'C3NativeAgent'),
        environment=dict(import_path=prefix+'C3AgentEnvironment',kwargs=dict(launch=launch,approval=str(Path(approval).absolute()),
            claim=_claim,admission_claim=admission_claim,run_directory=str(destination),supervision=_supervision)),
        verifier=dict(import_path=prefix+'C3AgentVerifier'))))
    result=await trial.run()
    if result.exception_info is not None:raise ContractError('Native C3 agent Trial failed; inspect private result.json')
    return result
