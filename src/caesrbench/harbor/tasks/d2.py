"""D2 preparation helpers for the draft Harbor interface.

These helpers do not dispatch stages, issue acceptance receipts, or export a
runnable Harbor task. A source-public copy retains its historical budget. The
shared lifecycle/public-binding migration must precede runtime integration.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import shutil

from caesrbench.harbor.adapters import ValidationResult
from caesrbench.harbor.registry import load_profiles
from caesrbench.harbor.schema import ContractError, FileIdentity, TaskBinding, TaskProfile

TASKS = tuple(f'D2.{i}' for i in range(1, 6))
RELEASE = 'c1-scoped-qualified-20261105'
PACKAGE_BYTES = 512 * 1024**2
MEASUREMENT_VERSIONS = dict(zip(TASKS, (
    'd2-joint-reconstruction-metrics-v3', 'd2-joint-reconstruction-metrics-v3',
    'd2-arctic-hybrid-reconstruction-v1', 'd2-image-supported-reconstruction-v1',
    'd2-traffic-observable-scene-v2')))
# Outer inventory is authoritative; source/MANIFEST.json contains parent records.
PINS = {
    'release.json': '207e1421c365d678375262c8360d2162913207007af6646fea7706c9ba7f0ad9',
    'task-selection.json': 'd6971452aefd21b5f249abbf3a777561550a5bd8dec02f5ace859ea7d47863b3',
    'inventory.json': '442d67c10b66f2b7642f9b1672afb3808e7852fa0ac8f61b73dfb2173ba11e04',
}
ENTRYPOINTS = {
    'prepare_source': 'source/src/caesrbench/runtime/c1_agent.py',
    'validate_submission': 'source/src/caesrbench/runtime/d2_reconstruction_submission.py',
    'judge_source': 'source/src/caesrbench/runtime/d2_reconstruction_stages.py',
    'score': 'source/src/caesrbench/tasks/d2_reconstruction/evaluation.py',
}
VALIDATOR_FILES = (
    'src/caesrbench/runtime/d2_reconstruction_submission.py',
    'src/caesrbench/tasks/d1_1_primitive_scene/blender_submission.py',
    'src/caesrbench/domains/scene_limits.py',
)


def file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def _task(task_id: str) -> None:
    if task_id not in TASKS:
        raise ContractError(f'Not a D2 task: {task_id}')


def check_profile(profile: TaskProfile) -> list[str]:
    """Reject changed scientific/resource exceptions; report unresolved fields."""
    task_id = profile.task_id
    _task(task_id)
    data = profile.data
    if data['profile'] != task_id.lower() + '-direct-reconstruction-v2':
        raise ContractError('Wrong direct reconstruction profile')
    stages = {s.stage_id: s for s in profile.stages}
    if any(s.data['kind'] in {'build', 'capture', 'replay', 'policy', 'simulator'} for s in profile.stages):
        raise ContractError('D2 has no post-submit build/execution stage')
    large = task_id in TASKS[2:]
    for name, cpu, seconds in (('development', 8, 3600), ('judge', 4, 1800 if large else 1200)):
        if name not in stages:
            raise ContractError(f'Missing D2 {name}')
        s = stages[name].data
        expected = dict(cpu_request=cpu, cpu_limit=cpu,
                        memory_request_mib=65536 if large else 32768,
                        memory_limit_mib=65536 if large else 32768,
                        gpu_count=1, gpu_types=['H100 80GB'],
                        workspace_mib=65536, runtime_mib=8192)
        if any(s['resources'].get(k) != v for k, v in expected.items()):
            raise ContractError(f'{task_id}/{name}: D2 allocation mismatch')
        if s['kind'] != name or s['active_seconds'] != seconds or s['budget_scope'] != name or s['concurrency'] != 1:
            raise ContractError(f'{task_id}/{name}: independent budget/concurrency mismatch')
    if stages['development'].data['resource_group'] == stages['judge'].data['resource_group']:
        raise ContractError('D2 judge requires a fresh resource group')
    if data.get('topology', {}).get('development_pods') != 1:
        raise ContractError('D2 development requires one Pod')
    for name in ('submission_bytes', 'snapshot_bytes'):
        if data['limits'].get(name) != PACKAGE_BYTES:
            raise ContractError(f'{name} must remain 512 MiB')
    capture = data['limits'].get('capture_bytes')
    if capture not in (None, PACKAGE_BYTES):
        raise ContractError('capture_bytes must remain 512 MiB')
    issues = profile.blockers()
    if capture is None:
        issues.append('D2-CAPTURE: selected release specifies capture_bytes=536870912; catalog has null.')
    if data.get('case_count') is None:
        issues.append('D2-UNIT: one released reconstruction case per task; observations are not separate trials.')
    issues.append('D2-HANDOFF: freeze/verify/transfer and development cleanup before judge require shared lifecycle binding.')
    return issues


class D2Preparation:
    """Explicit installation root, no search of author caches or sibling trees.

    source_commit records the inspected source checkout, not the identity of
    uncommitted/frozen bytes. Pinned manifests and per-file hashes bind those.
    """
    def __init__(self, release_root: Path, *, source_commit: str):
        self.root = Path(release_root).resolve()
        self.source_commit = source_commit
        for path, sha in PINS.items():
            FileIdentity(path, sha).verify(self.root)
        self.inventory = json.loads((self.root / 'inventory.json').read_text())
        selection = json.loads((self.root / 'task-selection.json').read_text())
        self.selected = {row['task']: row for row in selection['tasks'] if row['task'] in TASKS}
        if set(self.selected) != set(TASKS):
            raise ContractError('Selected release must contain all five D2 tasks')
        self.profiles = {k: v for k, v in load_profiles().items() if k in TASKS}
        for task_id, row in self.selected.items():
            check_profile(self.profiles[task_id])
            if row['profile'] != self.profiles[task_id].data['profile'] or row['measurement_version'] != MEASUREMENT_VERSIONS[task_id]:
                raise ContractError('Selected profile or measurement version changed')
            for visibility in ('public', 'private'):
                if row[visibility] != f'cases/{task_id}/{visibility}':
                    raise ContractError('Unexpected case layout')
                for name, sha in row[visibility + '_files'].items():
                    identity = FileIdentity(row[visibility] + '/' + name, sha)
                    if self.inventory.get(identity.path, {}).get('sha256') != sha:
                        raise ContractError(f'Selection/inventory mismatch: {identity.path}')

    def identity(self, path: str) -> FileIdentity:
        try:
            return FileIdentity(path, self.inventory[path]['sha256'])
        except KeyError as exc:
            raise ContractError(f'Missing selected dependency: {path}') from exc

    def binding(self, task_id: str) -> TaskBinding:
        _task(task_id)
        row = self.selected[task_id]
        public = tuple(self.identity(row['public'] + '/' + p) for p in sorted(row['public_files']))
        private = tuple(self.identity(row['private'] + '/' + p) for p in sorted(row['private_files']))
        entries = dict(ENTRYPOINTS, public_tool=row['public'] + '/interface/caesrbench/domains/reconstruction_tool.py')
        # Draft TaskBinding has no runtime_files field: trusted code stays out of
        # the public inventory. Audit evidence separately labels its runtime role.
        runtime = tuple(self.identity(p) for p in ENTRYPOINTS.values())
        return TaskBinding(task_id, self.profiles[task_id].sha256, self.source_commit,
                           FileIdentity('task-selection.json', PINS['task-selection.json']),
                           FileIdentity('release.json', PINS['release.json']),
                           public, private + runtime, entries)

    def bindings(self) -> tuple[TaskBinding, ...]:
        return tuple(self.binding(t) for t in TASKS)

    def copy_source_public(self, task_id: str, destination: Path) -> tuple[FileIdentity, ...]:
        """Copy only hashed public files for offline review, retaining old budgets.

        This is deliberately not DimensionAdapter.prepare_public: it does not
        produce the new operational budget or an accepted public-binding receipt.
        """
        binding = self.binding(task_id)
        destination = Path(destination).absolute()
        if destination.exists() or destination.is_symlink():
            raise ContractError('Source-public destination must not exist')
        if destination.resolve().is_relative_to(self.root):
            raise ContractError('Cannot write into the selected release')
        for member in binding.public_files:
            member.verify(self.root)
        destination.mkdir(parents=True)
        output = []
        try:
            for member in binding.public_files:
                relative = Path(member.path).relative_to(f'cases/{task_id}/public').as_posix()
                target = destination / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(self.root / member.path, target)
                copied = FileIdentity(relative, member.sha256)
                copied.verify(destination)
                output.append(copied)
        except BaseException:
            shutil.rmtree(destination)
            raise
        return tuple(output)

    def validate_submission(self, task_id: str, artifact: Path) -> ValidationResult:
        """Original static transport legality, not scene validity or acceptance."""
        _task(task_id)
        package = Path(__file__).resolve().parents[2]
        # Refuse to run a stale inherited validator. No release source is added
        # to sys.path and no submitted Python is imported or executed.
        for name in VALIDATOR_FILES:
            selected = self.identity('source/' + name)
            selected.verify(self.root)
            if file_hash(package / Path(name).relative_to('src/caesrbench')) != selected.sha256:
                raise ContractError(f'Local validator differs from selected release: {name}')
        from caesrbench.runtime import d2_reconstruction_submission as validator
        if Path(validator.__file__).resolve() != package / 'runtime/d2_reconstruction_submission.py':
            raise ContractError('Validator resolved outside this installation')
        try:
            inspected = validator.inspect_package(artifact, task_id)
            files = tuple(FileIdentity(p, sha) for p, sha in sorted(inspected['files'].items()))
        except (ValueError, OSError, RecursionError) as exc:
            return ValidationResult(False, (str(exc),), ())
        return ValidationResult(True, (), files)


def decode_score(task_id: str, report: dict) -> dict:
    """Pure score-only conversion, with no lifecycle/admission assertion.

    Reward retains the original 0..100 unit. Incomplete/invalid reports never
    receive an invented zero. Shared integration must independently bind trusted
    report/accepted-artifact hashes, failure status, and confirmed cleanup.
    """
    _task(task_id)
    from caesrbench.tasks.c1_scoring import aggregate, policy, digest
    if report.get('task_id') != task_id or report.get('metric_version') != 'c1-three-category-v1':
        raise ContractError('Wrong task/aggregate metric in D2 report')
    if report.get('measurement_metric_version') != MEASUREMENT_VERSIONS[task_id]:
        raise ContractError('Wrong D2 measurement version')
    if report.get('status') not in (None, 'evaluated', 'evaluated_engineering'):
        raise ContractError('Failure/status wrapper is not a D2 numeric score report')
    if report.get('score_status') not in (None, 'engineering', 'qualified', 'unavailable'):
        raise ContractError('Withheld or unknown D2 score status')
    category = report.get('category_scoring')
    p = policy(task_id)
    if not isinstance(category, dict) or category.get('policy_sha256') != digest(p):
        raise ContractError('Missing or changed D2 category policy')
    leaves = category.get('leaves')
    if not isinstance(leaves, dict) or set(leaves) != set(p['leaves']):
        raise ContractError('Missing or extra D2 score leaves')
    for key in ('artifact_valid', 'coverage_complete', 'complete'):
        if type(category.get(key)) is not bool:
            raise ContractError(f'Missing boolean {key}')
    try:
        expected = aggregate(task_id, {k: v['quality'] for k, v in leaves.items()},
                             artifact_valid=category['artifact_valid'], coverage_complete=category['coverage_complete'])
    except (ValueError, TypeError, KeyError) as exc:
        raise ContractError('Invalid D2 leaf measurements') from exc
    for key in ('version', 'report_schema', 'task_id', 'complete', 'missing_leaves', 'evaluation_status', 'categories'):
        if category.get(key) != expected[key]:
            raise ContractError(f'Inconsistent D2 category report: {key}')
    for name, leaf in expected['leaves'].items():
        if any(leaves[name].get(k) != leaf[k] for k in ('weight', 'category', 'contribution_points')):
            raise ContractError('Changed D2 leaf weights or contributions')
    score = expected['score']
    if score is not None and report.get('score_status') == 'unavailable':
        raise ContractError('Unavailable D2 result cannot publish a score')
    for actual in (category.get('score'), report.get('overall_score')):
        if score is None:
            if actual is not None:
                raise ContractError('Incomplete D2 result contains a score')
        elif isinstance(actual, bool) or not isinstance(actual, (int, float)) or not math.isfinite(actual) or not math.isclose(actual, score, rel_tol=0, abs_tol=1e-10):
            raise ContractError('Inconsistent/nonfinite D2 score')
    if report.get('missing_components') != expected['missing_leaves']:
        raise ContractError('Missing-component report disagrees with category completeness')
    return dict(task_id=task_id, status=expected['evaluation_status'],
                reward=report['overall_score'], reward_unit='points [0,100]',
                complete=expected['complete'], category_scoring=deepcopy(category),
                runtime_validated=False, benchmark_eligible=False)


def score_case_report(task_id: str, report: dict, *, cleanup_confirmed: bool | None,
                      evidence: list):
    """Convert a trusted numeric report into the shared, private CaseReport.

    The caller authenticates the report and cleanup evidence. This pure helper
    cannot prove either, and does not itself publish a Harbor reward.
    """
    from caesrbench.harbor.results import CaseReport
    _task(task_id)
    # The original judge emits a minimal invalid-submission report before metric
    # evaluation. Preserve its native zero privately; the shared status gate
    # suppresses it as a primary reward rather than scoring a failed judge.
    if report.get('status') == 'invalid_submission':
        score = report.get('overall_score')
        if (report.get('task_id', task_id) != task_id or type(score) not in (int, float)
                or score != 0 or not isinstance(report.get('reason'), str)):
            raise ContractError('Malformed original invalid-submission report')
        decoded = dict(status='invalid_submission', reward=score, reward_unit='points [0,100]')
    else:
        decoded = decode_score(task_id, report)
    return CaseReport.from_dict(dict(
        task_id=task_id, case_id=task_id, status=decoded['status'],
        cleanup_confirmed=cleanup_confirmed,
        scores={'overall_score': {'value': decoded['reward'], 'unit': decoded['reward_unit']}},
        raw_report=deepcopy(report), evidence=deepcopy(evidence)))
