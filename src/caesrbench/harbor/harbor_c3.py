"""Harbor 0.25.0 C3 recording and explicitly supervised native diagnostic entry.

Providers and drivers are trusted pinned controller code. This entry consumes
existing C3 mode APIs, with durable launch AND whole-admission reservations.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

from .c3_job import C3Job, SCOPE
from .schema import ContractError, canonical_bytes, digest
from .harbor_entry import (ArtifactControlEnvironment, BaseAgent, BaseEnvironment, BaseVerifier,
    TaskConfig, TrialConfig, Trial, VerifierResult, require_harbor, load_job,
    _json, _read, claim_approval, verify_claim, check_approval)


class C3RecordingAgent(BaseAgent):
    @staticmethod
    def name():return 'caesrbench-c3-recording-controller'
    def version(self):return '1'
    async def setup(self,environment):
        if not isinstance(environment,C3ControlEnvironment):raise ContractError('Explicit C3 environment required')
    async def run(self,instruction,environment,context):environment.recheck()


class C3ControlEnvironment(ArtifactControlEnvironment):
    """Reuse controller-only shell/transfer prohibitions; no artifact Job/API."""
    def __init__(self,*args,launch,approval,claim,admission_claim,run_directory,supervision=None,**kwargs):
        task=kwargs.get('task_env_config') or (args[4] if len(args)>4 else None)
        if task is None or task.env or kwargs.get('persistent_env') or kwargs.get('mounts'):
            raise ContractError('C3 controller accepts no injected environment or mounts')
        self.job,self.identity=load_job(**launch)
        if not isinstance(self.job,C3Job):raise ContractError('C3 provider must return a C3Job')
        self.approval=_json(_read(approval)[0])
        self.claim,self.admission_claim=claim,admission_claim
        self.run_directory=Path(run_directory).absolute()
        self.supervision=supervision
        self._launch,self._started=launch,False
        self.recheck()
        BaseEnvironment.__init__(self,*args,**kwargs)
        if self.trial_paths.trial_dir.absolute()!=self.run_directory/'trials/c3':
            raise ContractError('C3 trial differs from its exact durable claims')
    @staticmethod
    def type():return 'caesrbench-c3-recording-controller'
    def recheck(self):
        native=self.job.scope=='cluster_diagnostic'
        expected='harbor-c3-job-native-launch-v1' if native else 'harbor-c3-launch-v1'
        if not isinstance(self.job,C3Job) or self.identity.get('schema')!=expected:
            raise ContractError('Explicit C3 launch identity required')
        check_approval(self.approval,self.identity)
        verify_claim(self.claim,self.approval,self.identity,self.run_directory)
        if native:
            from .c3_job_supervisor import verify_worker
            verify_worker(self.run_directory,self.supervision,identity=self.identity,job=self.job,
                approval=self.approval,claim=self.claim)
        elif self.supervision is not None:
            raise ContractError('Recording C3 cannot borrow a native supervisor proof')
        inner_identity,inner_approval=self.job.admission_claim()
        check_approval(inner_approval,inner_identity)
        verify_claim(self.admission_claim,inner_approval,inner_identity,self.run_directory)
        if self.job.identity()!=self.identity['job']:raise ContractError('C3 job/install identity changed')
        _read(self._launch['config'],self.identity['config_sha256'])
        spec=importlib.util.find_spec(self.identity['provider'].split(':')[0])
        if spec is None or not spec.origin:raise ContractError('Pinned C3 provider unavailable')
        _read(spec.origin,self.identity['provider_sha256'])


class C3Verifier(BaseVerifier):
    async def verify(self):
        environment=self.environment
        if not isinstance(environment,C3ControlEnvironment):raise ContractError('C3 verifier requires C3 controller')
        environment.recheck()
        report=await environment.job.run(directory=self.trial_paths.verifier_dir/'c3',
            launch_check=environment.recheck)
        if (report.get('cleanup_confirmed') is not True or report.get('primary_score') is not None
                or report.get('scope')!=environment.job.scope
                or report.get('production_transport') is not (environment.job.scope=='cluster_diagnostic')
                or report.get('qualification_passed') is not False):
            raise ContractError('C3 verification incomplete or report scope changed')
        environment.c3_result=report
        return VerifierResult(rewards={})


def _verifier_seconds(job):
    return 120+sum(r.active_seconds+r.summary_seconds+
        (r.controls.queue_seconds if r.controls.pod_create_seconds is None
         else len(r.stage_ids)*r.controls.allocation_seconds)+
        r.controls.setup_seconds+r.controls.transfer_seconds+r.controls.cleanup_seconds for r in job.requests)


async def run_trial(*,launch,approval,destination,_supervision=None,_claim=None):
    require_harbor()
    job,identity=load_job(**launch)
    if not isinstance(job,C3Job) or job.scope not in (SCOPE,'cluster_diagnostic') or identity.get('allow_models') is not False:
        raise ContractError('Only exact model-free C3 jobs are enabled')
    native=job.scope=='cluster_diagnostic'
    if not native and (_supervision is not None or _claim is not None):
        raise ContractError('Recording C3 does not accept externally supplied supervisor claims')
    destination=Path(destination).absolute()
    if (destination.exists() and not native) or any(p.is_symlink() for p in (destination,*destination.parents)):
        raise ContractError('C3 launch requires a fresh trusted destination')
    value=_json(_read(approval)[0])
    check_approval(value,identity)
    if native:
        from .c3_job_supervisor import verify_worker
        verify_worker(destination,_supervision,identity=identity,job=job,approval=value,claim=_claim)
    inner_identity,inner_approval=job.admission_claim()
    check_approval(inner_approval,inner_identity)
    # Both use the established UID-scoped, O_EXCL, durable fsynced ledger.
    # A crash consumes permission. A new approval cannot replay this admission.
    claim=_claim if native else claim_approval(value,identity,destination)
    admission_claim=claim_approval(inner_approval,inner_identity,destination)
    seconds=_verifier_seconds(job)
    config=TaskConfig.model_validate(dict(metadata=dict(caesrbench_c3_recording=not native,
        primary_score_allowed=False,launch_sha256=digest(identity)),agent=dict(timeout_sec=60),
        verifier=dict(timeout_sec=seconds),environment=dict(cpus=1,memory_mb=128,storage_mb=64,
        gpus=0,network_mode='no-network',build_timeout_sec=60)))
    task=destination/'task';(task/'environment').mkdir(parents=True);(task/'tests').mkdir()
    (task/'instruction.md').write_text('Consume the exact source-pinned C3 '+
        ('native diagnostic' if native else 'recording')+' job; no model.\n')
    (task/'task.toml').write_text(config.model_dump_toml())
    (task/'tests/test.sh').write_text('#!/bin/sh\necho "Explicit C3Verifier required" >&2\nexit 78\n')
    (destination/'launch.json').write_bytes(canonical_bytes(identity))
    (destination/'claims.json').write_bytes(canonical_bytes(dict(launch=claim,admission=admission_claim)))
    prefix='caesrbench.harbor.harbor_c3:'
    trial=await Trial.create(TrialConfig.model_validate(dict(task=dict(path=str(task)),
        trials_dir=str(destination/'trials'),trial_name='c3',agent=dict(import_path=prefix+'C3RecordingAgent'),
        environment=dict(import_path=prefix+'C3ControlEnvironment',kwargs=dict(launch=launch,
            approval=str(Path(approval).absolute()),claim=claim,admission_claim=admission_claim,
            run_directory=str(destination),supervision=_supervision)),
        verifier=dict(import_path=prefix+'C3Verifier'))))
    result=await trial.run()
    if result.exception_info is not None:raise ContractError('C3 Harbor trial failed; inspect private result.json')
    return result
