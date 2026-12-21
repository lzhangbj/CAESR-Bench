"""D6 preparation helpers for the draft Harbor interface.

No runner, trusted receipt issuer, or runtime fallback lives here. Source public
packages are historical previews; their 6000-second tools must not be launched
as Harbor trials. All paths in bindings are relative to an explicit installation.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import shutil
from typing import Mapping, Sequence

from caesrbench.harbor.adapters import ValidationResult
from caesrbench.harbor.registry import load_profiles
from caesrbench.harbor.schema import ContractError, FileIdentity, TaskBinding, TaskProfile

TASK_IDS = tuple(f'D6.{i}' for i in range(1, 6))
RELEASE_ID = 'c2-release-20261105-r2'
RELEASE_SHA256 = '4e6d84caa29f7a27bf73aa8393bbee2251d6f80451ad17c784d0b135544483ad'
SELECTOR_SHA256 = 'c7751a8bd8895ee17e801cb708811e9a887c594fe300aa76a581658d88833cde'
SELECTOR_PATH = 'doc/implementation/tasks/C2_CURRENT.json'
RELEASE_PREFIX = f'releases/{RELEASE_ID}'


@dataclass(frozen=True)
class TaskDefinition:
    public_root: str
    corpus_version: str
    runtime: str
    execution: str
    scorer: str
    required_files: tuple[str, ...]
    kind: str


DEFINITIONS = {
    'D6.1': TaskDefinition('tasks/D6.1/package/public', 'c2-core12-v1', 'assets/runtimes/D6.1',
        'src/caesrbench/tasks/c2_common/session.py', 'tasks/D6.1/stage_code/stage_score.py',
        ('submission.json', 'summary.md'), 'command'),
    'D6.2': TaskDefinition('tasks/D6.2/public', 'c2-core12-v1', 'assets/runtimes/D6.2',
        'scripts/d6_2/evaluate.py', 'scripts/d6_2/score.py', ('material.py', 'summary.md'), 'python_callback'),
    'D6.3': TaskDefinition('tasks/D6.3/public', 'c2-core12-v2', 'assets/runtimes/shared-cpu',
        'src/caesrbench/tasks/d6_common/independent.py', 'scripts/d6_3/scoring.py',
        ('process.py', 'summary.md'), 'python_callback'),
    'D6.4': TaskDefinition('tasks/D6.4/public', 'c2-core12-v1', 'assets/runtimes/D6.4',
        'scripts/d6_4_task/evaluate_pilot.py', 'scripts/d6_4_task/score.py',
        ('submission.json', 'summary.md'), 'command'),
    'D6.5': TaskDefinition('tasks/D6.5/release-r2/public', 'c2-core12-v1', 'assets/runtimes/D6.5',
        'scripts/d6_5_pilot/evaluate.py', 'src/caesrbench/tasks/d6_5_permanent/score.py',
        ('material.py', 'summary.md'), 'python_callback'),
}


def validate_corpus(task_id: str, corpus: Mapping) -> None:
    """Use the original core12 validator, then check the selected task/version."""
    from caesrbench.tasks.c2_common.corpus import validate_config
    if task_id not in DEFINITIONS:
        raise ContractError('Unknown D6 task')
    if corpus.get('task_id') != task_id or corpus.get('corpus_version') != DEFINITIONS[task_id].corpus_version:
        raise ContractError('D6 corpus task/version mismatch')
    validate_config(dict(corpus))


def audit_profile(profile: TaskProfile) -> dict:
    """Check D6 exceptions without changing the shared catalog or filling nulls."""
    task_id = profile.task_id
    if task_id not in DEFINITIONS:
        raise ContractError('Expected a D6 profile')
    data = profile.data
    stages = {s.stage_id: s for s in profile.stages}
    errors = []

    def require(ok, message):
        if not ok:
            errors.append(message)

    require(data['profile'] == f'{task_id}:{DEFINITIONS[task_id].corpus_version}', 'corpus profile identity')
    require(data.get('case_count') == 12, 'one submission must cover 12 cases')
    require(data['limits']['submission_bytes'] == 5 * 1024**3, '5 GiB submission cap')
    slots = 2 if task_id == 'D6.1' else 1
    require(data['topology']['case_chain_slots'] == slots, 'case chain concurrency')
    for name, seconds in [('development', 3600), ('judge', 600)]:
        s = stages[name].data
        require(s['active_seconds'] == seconds, name + ' budget')
        expected = dict(cpu_request=16, cpu_limit=16, memory_request_mib=32768,
                        memory_limit_mib=32768, gpu_count=1, gpu_types=['H100 80GB'],
                        workspace_mib=65536, runtime_mib=24576)
        require(s['resources'] == expected, name + ' resources')
    execution = stages['execution'].data
    require(execution['active_seconds'] == 1200 and execution.get('shared_scope_limit_seconds') == 1200,
            'shared 1200-second execution deadline')
    require(execution['budget_scope'] != stages['judge'].data['budget_scope'], 'separate judge clock')
    require(execution['resources']['gpu_count'] == (1 if task_id == 'D6.1' else 0), 'execution GPU exception')
    resource_revision = data.get('execution_resource_revision')
    if resource_revision is not None:
        from .d6_resources import REVISION, execution_resources, execution_limits
        require(resource_revision == REVISION, 'unknown D6 execution resource revision')
        require(data.get('execution_resource_parent_sha256') ==
                load_profiles(revision='round2')[task_id].sha256, 'resource parent identity')
        require(execution['resources'] == execution_resources(task_id), 'D6 unified execution resources')
        require(execution.get('execution_limits') == execution_limits(task_id), 'D6 execution limits')
    elif task_id == 'D6.1':
        require(execution['resources'] == dict(cpu_request=8, cpu_limit=8, memory_request_mib=32768,
            memory_limit_mib=32768, gpu_count=1, gpu_types=['H100 80GB'], workspace_mib=20480,
            runtime_mib=24576), 'D6.1 execution resource exception')
    elif task_id != 'D6.4':
        resources = execution['resources']
        require(all(resources[k] == value for k, value in dict(cpu_request=16, cpu_limit=16,
            memory_request_mib=16384, memory_limit_mib=16384, workspace_mib=13312).items()),
            'CPU numerical execution resource exception')
    else:
        require(bool(execution['unresolved']), 'D6.4 batch decision remains unresolved')
    require(execution['concurrency'] == slots and stages['judge'].data['concurrency'] == slots,
            'execution/judge must share case chain slots')
    require(stages['judge'].data.get('requires_previous_resource_release') is True, 'release execution before judge')
    require(stages['judge'].data.get('algorithm_device') == 'CPU', 'CPU scorer preserved')
    media = data['media_build']
    index = TASK_IDS.index(task_id)
    require(media['samples'] == (32, 32, 12, 32, 32)[index], 'original media samples')
    require(media['denoise_device'] == ('GPU', 'CPU', 'CPU', 'GPU', 'CPU')[index], 'original denoiser device')
    require(media['resolution'] == ([960,720], [800,600], [2560,1440], [960,720], [1280,960])[index], 'media resolution')
    require(media['blender_version'] == '4.5.3' and media['device'] == 'CUDA' and media['per_trial'] is False,
            'offline CUDA media identity')
    if task_id == 'D6.5':
        require(execution['inner_limits']['material_state_bytes'] == 8 * 1024**2, '8 MiB material state cap')
    return dict(task_id=task_id, profile_sha256=profile.sha256, errors=errors,
                unresolved=profile.blockers() + media['unresolved'], observed=data.get('observed'),
                stages=[s.data for s in profile.stages], media_build=media, topology=data['topology'],
                runtime_ready=False)


class D6Preparation:
    """Consume a reviewed allowlist; do not discover public files at export time.

    installation_root may be a fresh staged directory. It must contain the
    original selector and releases/<id>/ layout. No adjacent-worktree fallback.
    The maintainer supplies the audit JSON through a trusted channel.
    """
    def __init__(self, installation_root: Path, inventory: Mapping, profiles=None):
        self.root = Path(installation_root).resolve()
        self.inventory = inventory
        self.profiles = load_profiles() if profiles is None else profiles
        if inventory['release_sha256'] != RELEASE_SHA256 or inventory['selector_sha256'] != SELECTOR_SHA256:
            raise ContractError('Unexpected selected D6 release/selector')
        self._bindings = {}
        for task_id in TASK_IDS:
            row = inventory['tasks'][task_id]
            profile = self.profiles[task_id]
            if audit_profile(profile)['errors']:
                raise ContractError('D6 profile violates task exceptions')
            if row['profile_sha256'] != profile.sha256:
                raise ContractError('Stale D6 profile audit')
            public, private = [], []
            for path, value in row['files'].items():
                identity = FileIdentity(f'{RELEASE_PREFIX}/{path}', value['sha256'])
                expected_public = path.startswith(DEFINITIONS[task_id].public_root + '/')
                if (value['visibility'] == 'public') != expected_public:
                    raise ContractError('Public inventory escapes selected public root')
                (public if expected_public else private).append(identity)
            entrypoints = {name: f'{RELEASE_PREFIX}/{path}' for name, path in row['entrypoints'].items()}
            self._bindings[task_id] = TaskBinding(task_id, profile.sha256, inventory['source_commit'],
                FileIdentity(SELECTOR_PATH, SELECTOR_SHA256),
                FileIdentity(f'{RELEASE_PREFIX}/release.json', RELEASE_SHA256),
                tuple(public), tuple(private), entrypoints)

    def bindings(self) -> tuple[TaskBinding, ...]:
        return tuple(self._bindings.values())

    def _check_binding(self, binding):
        if self._bindings.get(binding.task_id) != binding:
            raise ContractError('Foreign or modified binding')

    def _verified_json(self, binding, name):
        path = binding.entrypoints[name]
        identity = next(f for f in (*binding.public_files, *binding.private_files) if f.path == path)
        identity.verify(self.root)
        return json.loads((self.root / path).read_text())

    def prepare_public(self, binding: TaskBinding, destination: Path) -> tuple[FileIdentity, ...]:
        """Copy an immutable historical public preview, never a runnable trial.

        Caller must supply a fresh destination. Original budget/tools are retained
        byte-for-byte for review; new public clock/tool wiring is a shared gate.
        """
        self._check_binding(binding)
        binding.selector.verify(self.root)
        binding.release_manifest.verify(self.root)
        destination = Path(destination).absolute()
        if destination.resolve().is_relative_to(self.root) or self.root.is_relative_to(destination.resolve()):
            raise ContractError('Public preview must be outside the source installation')
        if destination.exists() or destination.is_symlink():
            raise FileExistsError(destination)
        for file in binding.public_files:
            file.verify(self.root)
        prefix = f'{RELEASE_PREFIX}/{DEFINITIONS[binding.task_id].public_root}/'
        destination.mkdir(parents=True)
        result = []
        try:
            for file in binding.public_files:
                target = file.path.removeprefix(prefix)
                out = destination / target
                out.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(self.root / file.path, out)
                identity = FileIdentity(target, file.sha256)
                identity.verify(destination)
                result.append(identity)
        except BaseException:
            shutil.rmtree(destination)
            raise
        return tuple(result)

    def validate_submission(self, binding: TaskBinding, artifact: Path) -> ValidationResult:
        """Original package/syntax check only; never imports the submitted module."""
        from caesrbench.tasks.c2_common.submission import check
        self._check_binding(binding)
        contract = self._verified_json(binding, 'contract')
        policy = contract['submission']['check_policy']
        definition = DEFINITIONS[binding.task_id]
        if (policy['kind'] != definition.kind or tuple(policy['required_files']) != definition.required_files
                or policy['max_bytes'] != 5 * 1024**3):
            raise ContractError('Source submission policy mismatch')
        try:
            checked = check(artifact, **policy)
        except (ValueError, OSError, UnicodeError) as exc:
            return ValidationResult(False, (str(exc),), ())
        return ValidationResult(True, (), tuple(FileIdentity(p, sha) for p, sha in checked['files'].items()))

    def post_submit_stages(self, binding, accepted_receipt):
        raise ContractError('Artifact runtime gate closed: shared invocation/receipt protocol is not frozen')

    def decode_result(self, binding, reports, lifecycle_receipt):
        raise ContractError('Runtime result gate closed: use convert_case_reports only for offline scorer fixtures')


def convert_case_reports(task_id: str, corpus: Mapping, rows: Sequence[Mapping], *, cleanup_confirmed: bool) -> dict:
    """Maintainer-only offline representation check, not an EvaluationResult.

    Reuse original D6/C2 aggregation; retain raw errors and all tail metrics.
    These inputs must come from a trusted scorer. This function cannot establish
    receipt provenance, frozen artifact identity, or runtime qualification.
    """
    from caesrbench.tasks.c2_common.reporting import aggregate, INFRA
    validate_corpus(task_id, corpus)
    normalized = [dict(row) for row in rows]
    for row in normalized:
        if 'case' in row and 'case_id' in row and row['case'] != row['case_id']:
            raise ContractError('Conflicting case identities')
        if row.get('task_id', task_id) != task_id:
            raise ContractError('Wrong scorer task identity')
        infrastructure = (row.get('failure_category') in INFRA or row.get('error_category') in INFRA
                          or row.get('status') in INFRA)
        if not infrastructure and row.get('metric_version') != 'c2-observable-v1:' + task_id:
            raise ContractError('Mixed or missing scorer metric version')
    report = aggregate(normalized, dict(corpus))
    coverage = report['coverage']
    status = ('infrastructure_error' if coverage['infrastructure_cases'] else
              'evaluated' if coverage['complete_corpus'] else 'incomplete')
    reward = report['primary_score'] if cleanup_confirmed is True else None
    return dict(task_id=task_id, corpus_version=corpus['corpus_version'],
                status=status if cleanup_confirmed is True else 'cleanup_unconfirmed',
                reward=reward, reward_units='percent', primary_metric='scores.tail_25.avg',
                report=report, native_reports=normalized, cleanup_confirmed=cleanup_confirmed,
                qualification='offline_conversion_only', runtime_verified=False)
