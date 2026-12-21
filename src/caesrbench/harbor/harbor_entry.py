"""Repeatable Harbor 0.25.0 entry for artifact and explicit development jobs.

Default is verification only. Providers are trusted controller code explicitly
allowlisted by module, callable and source SHA; neither config nor task files can
select additional executable plugins. Native D2.1 development uses its independently supervised two-lease layout;
other production development routes remain closed.
"""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import replace
import hashlib
import importlib.util
import inspect
import json
import math
import os
from pathlib import Path
import pwd
import re
import sys
import time
import types
from uuid import uuid4

from .harbor_integration import ArtifactJob
from .schema import ContractError, canonical_bytes, digest

# UID account state, not HOME/XDG/cwd/destination: copying an approval or changing
# a run directory cannot select a fresh claim store. There is no CLI override.
CLAIM_ROOT = Path(pwd.getpwuid(os.getuid()).pw_dir)/'.local/state/caesrbench/harbor-artifact-claims'


def _claim_directory():
    root = CLAIM_ROOT.absolute()
    if any(p.is_symlink() for p in (root, *root.parents)):
        raise ContractError('Claim store must have trusted unlinked ancestors')
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = root.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ContractError('Claim store must be private and owned by the controller UID')
    return root


def claim_approval(approval, identity, destination):
    """Consume a canonical approval once, including across copied sidecars.

    The exclusive reservation is deliberately never removed. A crash between
    reservation and atomic receipt publication consumes permission fail-closed.
    """
    check_approval(approval, identity)
    root = _claim_directory()
    key = digest(approval)
    try:
        fd = os.open(root/(key+'.claim'), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except FileExistsError as exc:
        raise ContractError('Launch approval already consumed or reserved') from exc
    with os.fdopen(fd, 'wb') as stream:
        stream.write(canonical_bytes(dict(approval_sha256=key)))
        stream.flush(); os.fsync(stream.fileno())
    value = dict(schema='harbor-artifact-claim-v1', approval_sha256=key,
        launch_sha256=digest(identity), destination=str(Path(destination).absolute()),
        controller_uid=os.getuid(), claimed_at=time.time())
    raw = canonical_bytes(value)
    temp = root/('.'+uuid4().hex+'.tmp')
    try:
        with temp.open('xb') as stream:
            stream.write(raw); stream.flush(); os.fsync(stream.fileno())
        temp.chmod(0o600)
        os.link(temp, root/(key+'.json'))
        directory_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try: os.fsync(directory_fd)
        finally: os.close(directory_fd)
    finally:
        temp.unlink(missing_ok=True)
    return dict(approval_sha256=key, receipt_sha256=hashlib.sha256(raw).hexdigest())


def verify_claim(claim, approval, identity, destination):
    if not isinstance(claim, dict) or set(claim) != {'approval_sha256','receipt_sha256'}:
        raise ContractError('Durable exact launch claim required')
    if any(not isinstance(value, str) or not re.fullmatch('[0-9a-f]{64}', value) for value in claim.values()):
        raise ContractError('Exact claim receipt and approval SHA-256 required')
    key = digest(approval)
    if claim['approval_sha256'] != key:
        raise ContractError('Launch claim belongs to another approval')
    root = _claim_directory()
    if _json(_read(root/(key+'.claim'))[0]) != {'approval_sha256':key}:
        raise ContractError('Launch reservation identity changed')
    receipt = _json(_read(root/(key+'.json'), claim['receipt_sha256'])[0])
    if (receipt.get('schema') != 'harbor-artifact-claim-v1'
            or receipt.get('approval_sha256') != key
            or receipt.get('launch_sha256') != digest(identity)
            or receipt.get('destination') != str(Path(destination).absolute())
            or receipt.get('controller_uid') != os.getuid()):
        raise ContractError('Launch claim identity or destination mismatch')


def _json(raw):
    def pairs(rows):
        result = {}
        for key, value in rows:
            if key in result:
                raise ContractError('Duplicate JSON key')
            result[key] = value
        return result
    result = json.loads(raw, object_pairs_hook=pairs)
    canonical_bytes(result)
    if not isinstance(result, dict):
        raise ContractError('JSON object required')
    return result


def _read(path, expected=None):
    path = Path(path)
    if any(p.is_symlink() for p in (path, *path.parents)) or not path.is_file() or path.stat().st_size > 4 * 1024**2:
        raise ContractError('Small regular controller input required')
    with path.open('rb') as stream:
        raw = stream.read(4 * 1024**2 + 1)
    if len(raw) > 4 * 1024**2:
        raise ContractError('Controller input exceeds limit')
    sha = hashlib.sha256(raw).hexdigest()
    if expected is not None and sha != expected:
        raise ContractError('Pinned controller input changed')
    return raw, sha


def load_job(*, provider, allow_provider, config, config_sha256):
    """Load one explicitly allowlisted provider from verified source bytes.

    The allowlist is a trusted launch argument, never read from task/config.
    Imports of that provider's dependencies remain the pinned installation's
    responsibility; this is not a sandbox for untrusted Python providers.
    """
    if not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*:[A-Za-z_]\w*', provider):
        raise ContractError('Provider must be an explicit module:factory')
    if not isinstance(allow_provider, dict) or provider not in allow_provider:
        raise ContractError('Provider is not in independent launch allowlist')
    if any(not isinstance(value, str) or not re.fullmatch('[0-9a-f]{64}', value)
           for value in (allow_provider[provider], config_sha256)):
        raise ContractError('Exact provider and configuration SHA-256 pins required')
    module_name, function = provider.split(':')
    spec = importlib.util.find_spec(module_name)
    if spec is None or not spec.origin or not spec.origin.endswith('.py'):
        raise ContractError('Provider must have inspectable Python source')
    raw, source_sha = _read(spec.origin, allow_provider[provider])
    config_raw, config_sha = _read(config, config_sha256)
    # Execute the exact checked bytes, not a potentially stale pyc/import cache.
    module = types.ModuleType(module_name)
    module.__file__, module.__package__, module.__spec__ = spec.origin, module_name.rpartition('.')[0], spec
    old = sys.modules.get(module_name)
    sys.modules[module_name] = module
    try:
        exec(compile(raw, spec.origin, 'exec'), module.__dict__)
        factory = getattr(module, function, None)
        if not callable(factory):
            raise ContractError('Allowlisted provider factory is missing')
        job = factory(_json(config_raw))
    finally:
        if old is None:
            sys.modules.pop(module_name, None)
        else:
            sys.modules[module_name] = old
    from .allocation_policy import bind_launch_window
    from .development_run import DevelopmentJob
    if isinstance(job,DevelopmentJob):
        identity=dict(schema='harbor-development-launch-v1',provider=provider,provider_sha256=source_sha,
            config_sha256=config_sha,job=job.identity(),reused_accepted_candidate=False,
            allow_models=job.harness.identity()['model_calls_allowed'],harbor_version='0.25.0')
        return bind_launch_window(job,identity)
    from .c3_agent_job import NativeC3AgentJob
    if type(job) is NativeC3AgentJob:
        job_identity=job.identity()
        if (job.scope!='cluster_diagnostic' or job.allow_models is not True
                or job_identity.get('production_transport') is not True
                or job_identity.get('allow_models') is not True):
            raise ContractError('Exact supervised native C3 agent job required')
        return bind_launch_window(job,dict(schema='harbor-c3-agent-native-launch-v1',provider=provider,
            provider_sha256=source_sha,config_sha256=config_sha,job=job_identity,
            reused_accepted_candidate=False,allow_models=True,harbor_version='0.25.0'))
    from .c3_job import C3Job
    if isinstance(job,C3Job):
        native=job.scope=='cluster_diagnostic'
        job_identity=job.identity()
        if native and job_identity.get('production_transport') is not True:
            raise ContractError('Native C3 job requires its exact reviewed transport identity')
        return bind_launch_window(job,dict(schema='harbor-c3-job-native-launch-v1' if native else 'harbor-c3-launch-v1',
            provider=provider,provider_sha256=source_sha,
            config_sha256=config_sha,job=job_identity,reused_accepted_candidate=job.mode!='online',
            allow_models=False,harbor_version='0.25.0'))
    from .d52_native_job import D52NativeJob
    if type(job) is D52NativeJob:
        job_identity=job.identity()
        if (job.scope!='cluster_diagnostic' or job.allow_models is not False
                or job_identity.get('production_transport') is not True):
            raise ContractError('Exact supervised native D5.2 diagnostic job required')
        return bind_launch_window(job,dict(schema='harbor-d52-native-launch-v1',provider=provider,provider_sha256=source_sha,
            config_sha256=config_sha,job=job_identity,reused_accepted_candidate=True,
            allow_models=False,harbor_version='0.25.0'))
    from .d43_native_job import D43NativeJob
    if type(job) is D43NativeJob:
        job_identity=job.identity()
        if (job.scope!='cluster_diagnostic' or job.allow_models is not False
                or job.continuation is not None or job_identity.get('production_transport') is not True):
            raise ContractError('Exact supervised fixed-accepted D4.3 diagnostic job required')
        return bind_launch_window(job,dict(schema='harbor-d43-native-job-launch-v1',provider=provider,provider_sha256=source_sha,
            config_sha256=config_sha,job=job_identity,reused_accepted_candidate=True,
            allow_models=False,harbor_version='0.25.0'))
    if not isinstance(job, ArtifactJob):
        raise ContractError('Provider must return ArtifactJob, DevelopmentJob, C3Job, NativeC3AgentJob, D52NativeJob or D43NativeJob')
    identity = dict(schema='harbor-artifact-launch-v1', provider=provider,
        provider_sha256=source_sha, config_sha256=config_sha, job=job.identity(),
        reused_accepted_candidate=True, allow_models=False, harbor_version='0.25.0')
    return bind_launch_window(job,identity)


def check_approval(approval, identity, *, now=None):
    native_c3=identity.get('schema')=='harbor-c3-native-launch-v1'
    native_job=identity.get('schema') in ('harbor-c3-job-native-launch-v1','harbor-c3-native-admission-claim-v1')
    native_agent=identity.get('schema') in ('harbor-c3-agent-native-launch-v1','harbor-c3-agent-admission-claim-v1')
    native_d52=identity.get('schema') in ('harbor-d52-native-launch-v1','harbor-d52-native-admission-claim-v1')
    native_d43=identity.get('schema') in ('harbor-d43-native-job-launch-v1','harbor-d43-native-job-admission-claim-v1')
    development=identity.get('schema')=='harbor-development-launch-v1'
    c3=identity.get('schema') in ('harbor-c3-launch-v1','harbor-c3-admission-claim-v1')
    purpose=('bounded-c3-native-agent-diagnostic' if native_agent else
        'bounded-d43-native-job-diagnostic' if native_d43 else 'bounded-d52-native-job-diagnostic' if native_d52 else 'bounded-c3-native-job-diagnostic' if native_job else
        'bounded-c3-native-diagnostic' if native_c3 else 'bounded-c3-recording-verification' if c3 else
        'bounded-development-verification' if development else 'bounded-existing-artifact-verification')
    if (set(approval) != {'schema', 'launch_sha256', 'purpose', 'scope', 'allow_models', 'not_before', 'expires_at'}
            or approval['schema'] != 'harbor-artifact-launch-approval-v1'
            or approval['launch_sha256'] != digest(identity)
            or approval['purpose'] != purpose
            or approval['scope'] != identity['job']['scope']
            or (native_c3 and (identity['job']['scope']!='cluster_diagnostic' or identity.get('allow_models') is not False))
            or (native_job and (identity['job']['scope']!='cluster_diagnostic' or identity.get('allow_models') is not False))
            or (native_agent and (identity['job']['scope']!='cluster_diagnostic' or identity.get('allow_models') is not True))
            or (native_d43 and (identity['job']['scope']!='cluster_diagnostic' or identity.get('allow_models') is not False))
            or (native_d52 and (identity['job']['scope']!='cluster_diagnostic' or identity.get('allow_models') is not False))
            or type(approval['allow_models']) is not bool or approval['allow_models'] != (identity.get('allow_models',False) if development or native_agent else False)):
        raise ContractError('Explicit exact-purpose launch approval required')
    from .allocation_policy import approval_window_seconds
    maximum_window=approval_window_seconds(identity)
    start, end = approval['not_before'], approval['expires_at']
    if (any(type(v) not in (int, float) or not math.isfinite(v) for v in (start, end))
            or not 0 < end - start <= maximum_window
            or not start <= (time.time() if now is None else now) < end):
        raise ContractError('Launch approval is outside its finite window')


# The actual Harbor classes are deliberately imported only by a pinned Harbor
# interpreter. Pure job/approval inspection above does not require Harbor.
from .harbor_bridge import require_harbor
from harbor.agents.base import BaseAgent
from harbor.environments.base import BaseEnvironment
from harbor.environments.capabilities import EnvironmentCapabilities
from harbor.models.task.config import TaskConfig
from harbor.models.trial.config import TrialConfig
from harbor.models.verifier.result import VerifierResult
from harbor.trial.trial import Trial
from harbor.verifier.base import BaseVerifier


class AcceptedArtifactAgent(BaseAgent):
    """No development and no model: check an existing accepted candidate only."""
    @staticmethod
    def name(): return 'caesrbench-existing-accepted-artifact'
    def version(self): return '1'
    async def setup(self, environment):
        if not isinstance(environment, ArtifactControlEnvironment):
            raise ContractError('Artifact control environment required')
    async def run(self, instruction, environment, context):
        environment.recheck()


class ArtifactControlEnvironment(BaseEnvironment):
    """Controller-only Harbor bookkeeping; task stages use registered backends.

    There is no guest shell, uploaded candidate, model, or resource allocation
    here. The verifier owns the real artifact backend lifecycle separately.
    """
    def __init__(self, *args, launch, approval, claim, run_directory, supervision=None, **kwargs):
        task = kwargs.get('task_env_config') or (args[4] if len(args) > 4 else None)
        if task is None or task.env or kwargs.get('persistent_env') or kwargs.get('mounts'):
            raise ContractError('Controller environment accepts no injected env or mounts')
        self.job, self.identity = load_job(**launch)
        self.approval = _json(_read(approval)[0])
        self.claim, self.run_directory = claim, Path(run_directory)
        self.supervision = supervision
        self._launch = launch
        self._started = False
        self.recheck()
        if self.job.launch_gate is not None:
            self.job.launch_gate.arm(self.recheck)
        super().__init__(*args, **kwargs)
        if self.trial_paths.trial_dir.absolute() != self.run_directory.absolute()/'trials/artifact':
            raise ContractError('Harbor trial directory differs from durable launch claim')
    def recheck(self):
        check_approval(self.approval, self.identity)
        verify_claim(self.claim, self.approval, self.identity, self.run_directory)
        if self.identity['job']['scope'] == 'cluster_diagnostic' or self.supervision is not None:
            from .harbor_supervisor import verify_worker
            verify_worker(self.run_directory, self.supervision, identity=self.identity,
                job=self.job, approval=self.approval, claim=self.claim)
        if self.job.identity() != self.identity['job']:
            raise ContractError('Artifact job changed before launch')
        _read(self._launch['config'], self.identity['config_sha256'])
        spec = importlib.util.find_spec(self.identity['provider'].split(':')[0])
        if spec is None or not spec.origin:
            raise ContractError('Provider source is unavailable')
        _read(spec.origin, self.identity['provider_sha256'])
    @staticmethod
    def type(): return 'caesrbench-artifact-controller'
    @property
    def capabilities(self): return EnvironmentCapabilities(disable_internet=True)
    def _validate_definition(self):
        if not self.environment_dir.is_dir(): raise ContractError('Missing control environment definition')
    async def start(self, force_build=False):
        if self._started: raise ContractError('Control environment already started')
        self.recheck()
        self._started = True
    async def stop(self, delete=True):
        if not delete: raise ContractError('Resource retention is not supported')
    async def exec(self, command, **kwargs):
        raise ContractError('Controller-only environment has no shell')
    async def ensure_dirs(self, dirs, *, chmod=True): return None
    async def empty_dirs(self, dirs, *, chmod=True): return None
    async def is_dir(self, path, user=None): return False
    async def is_file(self, path, user=None): return False
    async def upload_file(self, source_path, target_path):
        raise ContractError('Controller-only environment has no file upload')
    async def download_file(self, source_path, target_path):
        raise ContractError('Controller-only environment has no file download')
    async def upload_dir(self, source_dir, target_dir):
        # Harbor attempts to mirror agent logs. They already live on controller;
        # no bytes or credentials are copied into a task environment.
        if Path(source_dir).resolve() != self.trial_paths.agent_dir.resolve():
            raise ContractError('Only Harbor agent-log bookkeeping is supported')
    async def download_dir(self, source_dir, target_dir):
        raise ContractError('Controller-only environment has no directory download')


class ArtifactVerifier(BaseVerifier):
    async def verify(self):
        from .artifact import ArtifactRegistry, evaluate_artifact
        environment = self.environment
        if not isinstance(environment, ArtifactControlEnvironment):
            raise ContractError('ArtifactVerifier requires the explicit control environment')
        environment.recheck()
        job = environment.job
        registration = job.registry.resolve(job.binding)
        original_authorizer = registration.allocation_authorizer
        async def authorize():
            environment.recheck()
            if original_authorizer is not None:
                result = original_authorizer()
                if inspect.isawaitable(result): result = await result
                if result is not True: return False
            check_approval(environment.approval, environment.identity)
            return True
        registry = ArtifactRegistry()
        registry.register(replace(registration, allocation_authorizer=authorize))
        paths = self.trial_paths
        evaluation = await evaluate_artifact(registry=registry, binding=job.binding,
            package_root=job.package_root, accepted=job.accepted, development=job.development,
            controls=job.controls, admission=job.admission,
            destination=paths.verifier_dir/'artifact', case_chain_slots=job.case_chain_slots)
        environment.artifact_result = evaluation.result.data
        # Engineering evidence is private. Never turn diagnostic/candidate-zero
        # reports into formal Harbor rewards or qualification.
        # A finite diagnostic subset intentionally has incomplete *official*
        # coverage. Require exact admitted coverage, retaining that distinction.
        observed = [case['case_id'] for case in evaluation.result.data['cases']]
        if (len(observed) != len(job.admission.selected_case_ids)
                or set(observed) != set(job.admission.selected_case_ids)
                or not evaluation.result.data['cleanup_confirmed']
                or any(case['status'] in ('infrastructure_error', 'cancelled', 'incomplete')
                       for case in evaluation.result.data['cases'])):
            raise ContractError('Artifact verification incomplete or cleanup unconfirmed')
        return VerifierResult(rewards={})


async def run_trial(*, launch, approval, destination, _supervision=None, _claim=None):
    require_harbor()
    from .development_run import DevelopmentJob
    initial_job,_=load_job(**launch)
    from .c3_agent_job import NativeC3AgentJob
    if type(initial_job) is NativeC3AgentJob:
        from .harbor_c3_agent import run_trial as native_agent_trial
        return await native_agent_trial(launch=launch,approval=approval,destination=destination,
            _supervision=_supervision,_claim=_claim)
    from .c3_job import C3Job
    if isinstance(initial_job,C3Job):
        from .harbor_c3 import run_trial as c3_trial
        return await c3_trial(launch=launch,approval=approval,destination=destination,
                              _supervision=_supervision,_claim=_claim)
    if isinstance(initial_job,DevelopmentJob):
        from .harbor_development import run_trial as development_trial
        return await development_trial(launch=launch,approval=approval,destination=destination,_supervision=_supervision,_claim=_claim)
    from .d52_native_job import D52NativeJob
    if type(initial_job) is D52NativeJob:
        from .harbor_d52 import run_trial as d52_trial
        return await d52_trial(launch=launch,approval=approval,destination=destination,
            _supervision=_supervision,_claim=_claim)
    from .d43_native_job import D43NativeJob
    if type(initial_job) is D43NativeJob:
        from .harbor_d43 import run_trial as d43_trial
        return await d43_trial(launch=launch,approval=approval,destination=destination,
            _supervision=_supervision,_claim=_claim)
    if not isinstance(initial_job,ArtifactJob):
        raise ContractError('Exact registered artifact job required')
    from .verification import installation_verification
    # One Trial, one static installation. Accepted artifacts and mutable outputs
    # are outside this inventory; every new Trial begins with fresh byte checks.
    with installation_verification(initial_job.binding,initial_job.package_root):
        return await _run_artifact_trial(launch=launch,approval=approval,destination=destination,
            _supervision=_supervision,_claim=_claim)


async def _run_artifact_trial(*,launch,approval,destination,_supervision=None,_claim=None):
    destination = Path(destination).absolute()
    if ((destination.exists() and _supervision is None)
            or any(p.is_symlink() for p in (destination, *destination.parents))):
        raise ContractError('A new trusted run directory is required')
    job, identity = load_job(**launch)
    approval_value = _json(_read(approval)[0])
    check_approval(approval_value, identity)
    if identity['job']['scope'] == 'cluster_diagnostic' or _supervision is not None:
        from .harbor_supervisor import verify_worker
        verify_worker(destination, _supervision, identity=identity, job=job,
                      approval=approval_value, claim=_claim)
        claim = _claim
    else:
        if _claim is not None: raise ContractError('External claims require the exact resource supervisor')
        claim = claim_approval(approval_value, identity, destination)
    # Explicit conservative finite envelope; task activity/setup/queue/transfer
    # deadlines remain enforced independently by evaluate_artifact.
    from .artifact import invocation_plan
    registration = job.registry.resolve(job.binding)
    stage_seconds = {s.stage_id:s.data['active_seconds'] for s in registration.profile.stages}
    rows = [row for row in invocation_plan(registration, job.accepted)['rows']
            if row['case_id'] in job.admission.selected_case_ids
            and not (registration.execution_resume is not None and row['stage_id']=='execution')]
    seconds = 120 + sum(stage_seconds[row['stage_id']] for row in rows) + len(rows) * (
        job.controls.allocation_seconds + job.controls.setup_seconds + job.controls.transfer_seconds + job.controls.cleanup_seconds)
    if job.binding.task_id == 'D5.4':
        from .d54_native_backend import D54Factory
        if type(registration.backend_factory) is D54Factory:
            from .d54_native_budget import verifier_seconds
            seconds = verifier_seconds(registration.backend_factory)
    if job.binding.task_id == 'D6.5':
        from .d65_native_budget import extra_seconds
        seconds += extra_seconds(job)
    config = TaskConfig.model_validate(dict(metadata=dict(caesrbench_existing_artifact=True,
        primary_score_allowed=False, launch_sha256=digest(identity)), agent=dict(timeout_sec=60),
        verifier=dict(timeout_sec=seconds), environment=dict(cpus=1,memory_mb=128,
        storage_mb=64,gpus=0,network_mode='no-network',build_timeout_sec=60)))
    task = destination/'task'
    (task/'environment').mkdir(parents=True)
    (task/'tests').mkdir()
    (task/'instruction.md').write_text('Verify the exact previously accepted artifact; do not run a model.\n')
    (task/'task.toml').write_text(config.model_dump_toml())
    (task/'tests/test.sh').write_text('#!/bin/sh\necho "Trusted ArtifactVerifier import required" >&2\nexit 78\n')
    (destination/'launch.json').write_bytes(canonical_bytes(identity))
    prefix = 'caesrbench.harbor.harbor_entry:'
    trial = await Trial.create(TrialConfig.model_validate(dict(task=dict(path=str(task)),
        trials_dir=str(destination/'trials'), trial_name='artifact',
        agent=dict(import_path=prefix+'AcceptedArtifactAgent'),
        environment=dict(import_path=prefix+'ArtifactControlEnvironment',
                         kwargs=dict(launch=launch, approval=str(Path(approval).absolute()),
                                     claim=claim, run_directory=str(destination), supervision=_supervision)),
        verifier=dict(import_path=prefix+'ArtifactVerifier'))))
    result = await trial.run()
    if result.exception_info is not None:
        raise ContractError('Harbor trial failed; inspect its private result.json')
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--provider', required=True)
    parser.add_argument('--allow-provider', required=True, metavar='MODULE:FACTORY=SHA256')
    parser.add_argument('--config', required=True)
    parser.add_argument('--config-sha256', required=True)
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--approval')
    parser.add_argument('--destination')
    args = parser.parse_args(argv)
    key, separator, sha = args.allow_provider.partition('=')
    if not separator: parser.error('--allow-provider requires =SHA256')
    launch = dict(provider=args.provider, allow_provider={key:sha},
                  config=str(Path(args.config).absolute()), config_sha256=args.config_sha256)
    job, identity = load_job(**launch)
    if not args.execute:
        print(json.dumps(dict(verified=True, launch_sha256=digest(identity), identity=identity), sort_keys=True))
        return 0
    if not args.approval or not args.destination:
        parser.error('--execute requires --approval and --destination')
    asyncio.run(run_trial(launch=launch, approval=args.approval, destination=args.destination))
    print(json.dumps(dict(completed=True, launch_sha256=digest(identity), primary_score=None)))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
