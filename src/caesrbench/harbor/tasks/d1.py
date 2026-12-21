"""D1 preparation utilities; no Pod dispatch, acceptance issuance or qualification.

Source inventories are maintainer-only. Public preparation emits a new 3600s
package, never edits the selected release, and does not imply runtime readiness.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import shutil
import subprocess
from typing import Mapping

from caesrbench.harbor import SCHEMA_VERSION
from caesrbench.harbor.adapters import ValidationResult
from caesrbench.harbor.registry import load_profiles
from caesrbench.harbor.schema import ContractError, FileIdentity, TaskBinding, canonical_bytes, relative_path

TASKS = tuple(f'D1.{i}' for i in range(1, 6))
RELEASE = 'c1-scoped-qualified-20261105'
SELECTOR = 'doc/implementation/tasks/C1_CURRENT.json'
RELEASE_SHA256 = '207e1421c365d678375262c8360d2162913207007af6646fea7706c9ba7f0ad9'
TASK_MODULES = dict(zip(TASKS, ('d1_1_primitive_scene', 'd1_2_complex_object',
                               'd1_3_rigid_objects', 'd1_4_multi_human', 'd1_5_street')))
VALIDATOR_FILES = (
    'runtime/d1_submission.py', 'runtime/d1_profiles.py',
    'tasks/d1_1_primitive_scene/blender_submission.py',
    'domains/blend_submission.py', 'domains/scene_limits.py',
)


def sha256(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _json(path):
    return json.loads(Path(path).read_text())


def _task(task):
    if task not in TASKS:
        raise ContractError(f'Not a D1 task: {task}')
    return load_profiles()[task]


def _member(root, name):
    relative_path(name)
    path = Path(root) / name
    if any(p.is_symlink() for p in (path, *path.parents) if p.is_relative_to(root)):
        raise ContractError(f'Symlink in source: {name}')
    if not path.is_file():
        raise ContractError(f'Missing source: {name}')
    return path


def _source_paths(inventory):
    """Explicit D1 review scope, not a claim of a dynamic dependency closure."""
    prefixes = ('source/src/caesrbench/tasks/d1_', 'source/src/caesrbench/runtime/d1_',
                'source/private_data/d1_dependencies/')
    exact = {'source/src/caesrbench/' + p for p in VALIDATOR_FILES}
    exact |= {'source/src/caesrbench/' + p for p in (
        'runtime/c1_agent.py', 'runtime/c1_release.py', 'runtime/agent_time.py',
        'runtime/execution_profiles.py', 'runtime/kubernetes_backend.py',
        'runtime/kubernetes_qualification.py', 'runtime/scheduling.py',
        'runtime/probes/blender_runtime.py', 'runtime/probes/scientific_runtime.py', 'tasks/c1_scoring.py', 'tasks/c1_scoring_adapters.py')}
    exact |= {'source/' + p for p in ('requirements-tested.txt', 'runtime-dependencies.json',
                                    'BUILD.json', 'MANIFEST.json', 'pyproject.toml')}
    exact |= {'tools/' + p for p in ('grade.py', 'public_binding.py', 'scientific_admission.py')}
    # Include the source counterparts of every public SDK file when present.
    for path in inventory:
        if path.startswith(tuple(f'cases/{t}/public/interface/caesrbench/' for t in TASKS)):
            exact.add('source/src/caesrbench/' + path.split('/interface/caesrbench/', 1)[1])
    return sorted(p for p in inventory if p in exact or p.startswith(prefixes))


def audit_sources(source_root: Path, checkout: Path) -> dict:
    """Read-only, full-byte verification of selected D1 files; no runtime imports."""
    source_root, checkout = source_root.resolve(), checkout.resolve()
    selector = _member(source_root, SELECTOR)
    selector_hash = sha256(selector)
    chosen = _json(selector)
    release_rel = f'releases/{RELEASE}'
    if (source_root / relative_path(chosen['selected_release'])).resolve() != (source_root / release_rel).resolve():
        raise ContractError('C1 selector changed; review new release before binding')
    release = source_root / release_rel
    if (source_root/'releases/c1-current').resolve() != release.resolve():
        raise ContractError('C1 current alias and selector disagree')
    FileIdentity('release.json', RELEASE_SHA256).verify(release)
    if (release/'CANDIDATE_NOT_ADMITTED.json').exists():
        raise ContractError('Selected release has a pending admission marker')
    manifest = _json(release/'release.json')
    selection_hash = sha256(release/'task-selection.json')
    inventory_hash = sha256(release/'inventory.json')
    inventory = _json(release/'inventory.json')
    selection = _json(release/'task-selection.json')
    selected = {r['task']: r for r in selection['tasks'] if r['task'] in TASKS}
    if set(selected) != set(TASKS):
        raise ContractError('D1 selection incomplete')
    common = _source_paths(inventory)
    required = {'source/src/caesrbench/'+p for p in VALIDATOR_FILES}
    required |= {'tools/grade.py', 'tools/public_binding.py', 'tools/scientific_admission.py'}
    if not required <= set(common):
        raise ContractError('Required D1 validator or grading source missing from inventory')
    metadata = ['release.json', 'inventory.json', 'task-selection.json', 'readiness.json',
                'scientific-qualification.json', 'qualification/review.json',
                'reference-binding.json', 'dependency-audit.json']
    paths = set(common) | set(metadata)
    for task, row in selected.items():
        if row['profile'] != _task(task).data['profile']:
            raise ContractError(f'{task}: source/target ABI profile differs')
        if row['controller_runtime'] != 'source' or row['grader_runtime'] != 'source':
            raise ContractError(f'{task}: unexpected runtime route')
        for boundary in ('public', 'private'):
            if row[boundary] != f'cases/{task}/{boundary}':
                raise ContractError(f'{task}: unexpected {boundary} path')
            for rel, digest in row[boundary + '_files'].items():
                path = row[boundary] + '/' + relative_path(rel)
                if inventory[path]['sha256'] != digest:
                    raise ContractError(f'Selection/inventory mismatch: {path}')
                paths.add(path)
        paths.add(f'cases/{task}/release.json')
    files = []
    for path in sorted(paths):
        f = _member(release, path)
        observed = sha256(f)
        declared = inventory.get(path)
        if declared and (declared['sha256'] != observed or declared['bytes'] != f.stat().st_size):
            raise ContractError(f'Release inventory mismatch: {path}')
        boundary = 'public' if any(path.startswith(f'cases/{t}/public/') for t in TASKS) else 'private'
        if path.startswith('source/'):
            boundary = 'runtime' if path.startswith('source/private_data/') else 'source'
        if path in metadata or path.endswith('/release.json'):
            boundary = 'metadata'
        item = dict(source_path=release_rel+'/'+path, install_path='release/'+path,
                    release_path=path, sha256=observed, bytes=f.stat().st_size,
                    boundary=boundary, hash_verified=True, restored=False)
        if path.startswith('source/src/'):
            local = path.removeprefix('source/')
            main, inherited = source_root/local, checkout/local
            item.update(main_sha256=sha256(main) if main.is_file() else None,
                        inherited_sha256=sha256(inherited) if inherited.is_file() else None)
            item['action'] = 'retain_identical' if item['inherited_sha256'] == observed else 'review_import'
            item['owner'] = 'D1' if '/tasks/d1_' in path else 'shared'
        else:
            item.update(action='stage_from_selected_release', owner='D1' if path.startswith('cases/D1.') else 'shared')
        files.append(item)
    git = lambda root: subprocess.check_output(['git', '-C', str(root), 'rev-parse', 'HEAD'], text=True).strip()
    tasks = {}
    for task, row in selected.items():
        budget = _json(release/row['public']/'budget.json')
        observation_path = 'observations/manifest.json' if task == 'D1.1' else 'observations.json'
        observations = _json(release/row['public']/observation_path)
        tasks[task] = dict(profile_sha256=_task(task).sha256, source_selection=deepcopy(row),
            source_budget=budget, evaluation_unit='one development, one selected reconstruction scene, all views scored together',
            case_count=1, observation_manifest=observation_path,
            observation_count=len(observations) if isinstance(observations, list) else None,
            source_limits=dict(submission_bytes=_task(task).data['limits']['submission_bytes'],
                capture_bytes=16*1024**3, snapshot_bytes_by_role={
                    'development': _task(task).data['limits']['submission_bytes'],
                    'build': 16*1024**3, 'judge': 16*1024**3}),
            target_profile=_task(task).data,
            observed=None, runtime_ready=False, qualification='not_inherited')
    FileIdentity(SELECTOR, selector_hash).verify(source_root)
    FileIdentity('task-selection.json', selection_hash).verify(release)
    FileIdentity('inventory.json', inventory_hash).verify(release)
    return dict(schema='d1-source-preparation-v1', interface_version=SCHEMA_VERSION,
        audited_utc=datetime.now(timezone.utc).isoformat(), backend='model_free_local_filesystem', model=None,
        model_calls=0, source_commit=git(source_root), baseline_commit=git(checkout),
        source_release=manifest, selector=dict(path='selector.json', sha256=selector_hash),
        selector_source_path=SELECTOR, files=files, tasks=tasks,
        scope=dict(full_selected_file_bytes_verified=True, blender_executed=False, pods_started=False,
                   dependency_closure_verified=False, source_import_performed=False, runtime_ready=False))


def bindings(evidence: Mapping) -> tuple[TaskBinding, ...]:
    """Portable bindings to the source installation; not new execution bindings."""
    rows = {r['release_path']: r for r in evidence['files']}
    def identity(path):
        r = rows[path]
        return FileIdentity(r['install_path'], r['sha256'])
    result = []
    for task in TASKS:
        profile = _task(task)
        item = evidence['tasks'][task]
        if item['profile_sha256'] != profile.sha256:
            raise ContractError(f'{task}: target profile changed; refresh audit')
        selected = item['source_selection']
        public = tuple(identity(selected['public']+'/'+p) for p in sorted(selected['public_files']))
        private_paths = {selected['private']+'/'+p for p in selected['private_files']}
        # Schema has no runtime inventory yet: retain trusted runtime separately in
        # evidence, and include it in private binding solely for identity verification.
        private_paths |= {p for p, r in rows.items() if r['boundary'] in ('source', 'runtime', 'metadata')}
        private_paths |= {'tools/grade.py', 'tools/public_binding.py', 'tools/scientific_admission.py'}
        stage = 'd1_1_stages.py' if task == 'D1.1' else 'd1_stages.py'
        entrypoints = dict(source_prepare='release/source/src/caesrbench/runtime/c1_agent.py',
            source_build='release/source/src/caesrbench/runtime/'+stage,
            source_grade='release/tools/grade.py',
            public_check='release/'+selected['public']+'/interface/blender_submission.py')
        result.append(TaskBinding(task, profile.sha256, evidence['source_commit'],
            FileIdentity(**evidence['selector']), identity('release.json'), public,
            tuple(identity(p) for p in sorted(private_paths)), entrypoints))
    return tuple(result)


def migrate_budget(task: str, source: Mapping) -> dict:
    """Version public declarations from the shared profile; do not create a clock."""
    profile = _task(task)
    result = deepcopy(dict(source))
    if result.get('profile') != profile.data['profile']:
        raise ContractError('Source budget profile mismatch')
    result.update(development_seconds=3600, agent_time_policy='periodic-20m-final-10m-v1',
                  reminder_interval_seconds=1200, finalization_warning_seconds=600,
                  extra_five_minute_warning=False, submission_deadline_utc=None,
                  target_profile_sha256=profile.sha256, interface_version=SCHEMA_VERSION,
                  publication_version='d1-harbor-public-v1',
                  runtime_ready=False)
    if 'session_ready' in result:
        result['session_ready'] = False
    for role in ('development', 'build', 'judge'):
        target = next(s.data for s in profile.stages if s.data['kind'] == role)
        stage = result['stages'][role]
        clock_key = 'seconds' if task == 'D1.1' else 'active_seconds'
        stage[clock_key] = target['active_seconds']
        execution = stage if task == 'D1.1' else stage['execution']
        r = target['resources']
        execution.update(cpu_cores=r['cpu_limit'], memory_mib=r['memory_limit_mib'],
                         gpu_count=r['gpu_count'], workspace_mib=r['workspace_mib'])
        if task != 'D1.1':
            execution.update(command_wall_seconds=target['active_seconds'],
                             guest_file_bytes=r['workspace_mib']*1024**2,
                             runtime_storage_mib=r['runtime_mib'])
        else:
            execution['runtime_storage_mib'] = r['runtime_mib']
    return result


def _migrate_public_profile(data: bytes) -> bytes:
    """Version only the public SDK copy, with explicit source-shape checks."""
    replacements = {
        "'development': (8, 32768, 6000)": "'development': (8, 65536, 3600)",
        "'build': (4, 16384, 300), 'judge': (4, 16384, 1200)":
            "'build': (4, 65536, 300), 'judge': (4, 65536, 1200)",
        'snapshot_bytes=(512*1024**2 if role == "development" else workspace*1024**2)':
            'snapshot_bytes=(512*1024**2 if role == "development" else 16*1024**3)',
    }
    text = data.decode()
    for old, new in replacements.items():
        if text.count(old) != 1:
            raise ContractError('Public SDK source changed; review resource migration')
        text = text.replace(old, new)
    return text.encode()


def prepare_public(binding: TaskBinding, source_install: Path, destination: Path) -> tuple[FileIdentity, ...]:
    """Build a reviewable new public package from verified allowlisted source files.

    The package is explicitly not runnable until shared acceptance/public binding
    and dispatch are integrated. No source/private/runtime root is copied wholesale.
    """
    profile = _task(binding.task_id)
    if binding.profile_sha256 != profile.sha256:
        raise ContractError('Stale D1 profile binding')
    source_install = source_install.resolve()
    if destination.is_symlink() or destination.exists():
        raise ContractError('Public destination must be new')
    if destination.resolve().is_relative_to(source_install):
        raise ContractError('Public output must be outside source installation')
    prefix = f'release/cases/{binding.task_id}/public/'
    expected = []
    for entry in binding.public_files:
        if not entry.path.startswith(prefix):
            raise ContractError('Non-public path in D1 public inventory')
        entry.verify(source_install)
        expected.append((entry, entry.path.removeprefix(prefix)))
    if not {'TASK.md', 'budget.json'} <= {p for _, p in expected}:
        raise ContractError('Incomplete public contract')
    destination.mkdir(parents=True, exist_ok=False)
    try:
        for entry, relative in expected:
            out = destination/relative
            out.parent.mkdir(parents=True, exist_ok=True)
            data = (source_install/entry.path).read_bytes()
            if hashlib.sha256(data).hexdigest() != entry.sha256:
                raise ContractError('Source changed during public preparation')
            if relative == 'budget.json':
                data = (json.dumps(migrate_budget(binding.task_id, json.loads(data)), indent=2, allow_nan=False)+'\n').encode()
            elif relative == 'interface/caesrbench/runtime/d1_1_profiles.py':
                data = _migrate_public_profile(data)
            out.write_bytes(data)
        return tuple(FileIdentity(p.relative_to(destination).as_posix(), sha256(p))
                     for p in sorted(destination.rglob('*')) if p.is_file())
    except BaseException:
        shutil.rmtree(destination)
        raise


def stage_sources(evidence: Mapping, source_root: Path, destination: Path) -> None:
    """Restore the audited allowlist into a new maintainer installation."""
    source_root = source_root.resolve()
    if destination.exists() or destination.is_symlink() or destination.resolve().is_relative_to(source_root):
        raise ContractError('Source staging requires a new destination outside the source tree')
    entries = [(evidence['selector_source_path'], evidence['selector']['path'], evidence['selector']['sha256'])]
    entries += [(r['source_path'], r['install_path'], r['sha256']) for r in evidence['files']]
    if len({p for _, p, _ in entries}) != len(entries):
        raise ContractError('Duplicate staging destination')
    destination.mkdir(parents=True, exist_ok=False, mode=0o700)
    try:
        for source, target, digest in entries:
            relative_path(source)
            relative_path(target)
            FileIdentity(source, digest).verify(source_root)
            out = destination / target
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source_root/source, out)
            FileIdentity(target, digest).verify(destination)
        for binding in bindings(evidence):
            binding.verify(destination, _task(binding.task_id))
    except BaseException:
        shutil.rmtree(destination)
        raise


def validate_submission(task: str, artifact: Path, *, evidence: Mapping) -> ValidationResult:
    """Original static validator only: this is neither Blender validation nor acceptance."""
    profile = _task(task)
    local = Path(__file__).resolve().parents[2]
    rows = {r['release_path']: r for r in evidence['files']}
    for name in VALIDATOR_FILES:
        row = rows['source/src/caesrbench/'+name]
        FileIdentity(name, row['sha256']).verify(local)
    from caesrbench.tasks.d1_1_primitive_scene.blender_submission import inspect_package
    try:
        result = inspect_package(artifact, profile=profile.data['profile'],
                                 package_bytes=profile.data['limits']['submission_bytes'])
        return ValidationResult(True, (), tuple(FileIdentity(p, d) for p, d in sorted(result['files'].items())))
    except (ValueError, OSError) as exc:
        return ValidationResult(False, (str(exc),), ())


def decode_score_report(task: str, report: Mapping, *, cleanup_confirmed: bool | None) -> dict:
    """Lossless draft score projection of a trusted raw judge report.

    No scientific admission or lifecycle receipt is inferred. The future shared
    result layer must authenticate the report/cleanup and accepted submission.
    """
    _task(task)
    raw = deepcopy(dict(report))
    category = raw.get('category_scoring')
    effective_cleanup = False if raw.get('cleanup_confirmed') is False else cleanup_confirmed
    result = dict(task_id=task, native_status=raw.get('status'), raw_report=raw,
                  reward=None, status='incomplete', qualification='not_inherited',
                  cleanup_confirmed=effective_cleanup)
    if any(raw.get(key, task) != task for key in ('task', 'task_id')):
        raise ContractError('Native report task mismatch')
    if cleanup_confirmed is not True or raw.get('cleanup_confirmed') is False:
        result['status'] = 'infrastructure_error'
        return result
    if not isinstance(category, dict):
        return result
    if category.get('task_id') != task:
        raise ContractError('Score report task mismatch')
    if category.get('report_schema') != 'c1-score-only-v1':
        raise ContractError('Unknown score schema')
    for key in ('complete', 'coverage_complete', 'artifact_valid'):
        if type(category.get(key)) is not bool:
            raise ContractError(f'Explicit boolean {key} required')
    if not category['artifact_valid']:
        result['status'] = 'invalid_submission'
        return result
    if not category['complete'] or not category['coverage_complete']:
        return result
    if category.get('missing_leaves') != [] or category.get('evaluation_status') != 'evaluated':
        raise ContractError('Inconsistent complete category score')
    score = category.get('score')
    if type(score) not in (int, float) or not 0 <= score <= 100 or not math.isfinite(score):
        raise ContractError('Complete category score must be finite, within [0,100]')
    if raw.get('status') not in ('evaluated', 'evaluated_engineering', 'evaluated_qualified'):
        return result
    result.update(status='evaluated', reward=score)
    return result


def evaluation_result(task: str, report: Mapping | None, *, cleanup_confirmed: bool | None):
    """Feed the one selected scene to shared result gates, preserving 0–100 points.

    A weight of one is an identity projection, not an aggregation of camera views.
    Callers must retain raw reports privately and authenticate lifecycle evidence.
    """
    from caesrbench.harbor.results import CaseReport, weighted_aggregate
    _task(task)
    cases = []
    if report is not None:
        projected = decode_score_report(task, report, cleanup_confirmed=cleanup_confirmed)
        cases.append(CaseReport.from_dict(dict(task_id=task, case_id='selected_scene',
            status=projected['status'], cleanup_confirmed=projected['cleanup_confirmed'],
            scores={'category_scoring.score': {'value': projected['reward'], 'unit': 'points [0,100]'}},
            raw_report=projected['raw_report'], evidence=[])))
    return weighted_aggregate(task_id=task, expected_case_ids=('selected_scene',), reports=cases,
                              metric='category_scoring.score', weights={'selected_scene': 1})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--checkout', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--stage', type=Path)
    parser.add_argument('--public-output', type=Path)
    args = parser.parse_args()
    evidence = audit_sources(args.source, args.checkout)
    evidence['bindings'] = [dict(task_id=b.task_id, profile_sha256=b.profile_sha256,
        source_commit=b.source_commit, selector=asdict(b.selector), release_manifest=asdict(b.release_manifest),
        public_file_count=len(b.public_files), private_and_runtime_file_count=len(b.private_files),
        inventory_sha256=hashlib.sha256(canonical_bytes({f.path: f.sha256 for f in
            (*b.public_files, *b.private_files)})).hexdigest(),
        entrypoints=dict(b.entrypoints), schema_version=b.schema_version) for b in bindings(evidence)]
    if args.public_output and not args.stage:
        parser.error('--public-output requires --stage')
    if args.stage:
        stage_sources(evidence, args.source, args.stage)
        evidence['staged_installation'] = str(args.stage.resolve())
        for row in evidence['files']:
            row['restored'] = True
        evidence['scope']['source_import_performed'] = True
        if args.public_output:
            evidence['public_packages'] = {}
            for binding in bindings(evidence):
                destination = args.public_output / binding.task_id
                files = prepare_public(binding, args.stage, destination)
                evidence['public_packages'][binding.task_id] = dict(
                    path=str(destination.resolve()), files=[asdict(f) for f in files],
                    development_seconds=3600, runtime_ready=False,
                    manifest_sha256=hashlib.sha256(canonical_bytes({f.path: f.sha256 for f in files})).hexdigest())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(evidence, indent=2, ensure_ascii=False)+'\n')
    print(json.dumps(dict(tasks=len(evidence['tasks']), verified_files=len(evidence['files']),
                         bytes=sum(f['bytes'] for f in evidence['files']), runtime_ready=False)))


if __name__ == '__main__':
    main()
