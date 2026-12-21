"""D4 preparation helpers, not a runnable Harbor adapter.

All paths are supplied explicitly. Source exports retain the historical contract;
no launcher, Pod, deadline, submission acceptance or qualification is created.
Inventories and native reports are maintainer-only, never agent-facing metadata.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import shutil
import stat

from caesrbench.harbor.adapters import ValidationResult
from caesrbench.harbor.registry import load_profiles
from caesrbench.harbor.schema import ContractError, FileIdentity, TaskBinding, relative_path

TASKS = tuple(f'D4.{i}' for i in range(1, 6))
RELEASE = 'releases/c2-release-20261105-r2'
SELECTOR = 'doc/implementation/tasks/C2_CURRENT.json'
SELECTOR_SHA = 'c7751a8bd8895ee17e801cb708811e9a887c594fe300aa76a581658d88833cde'
RELEASE_SHA = '4e6d84caa29f7a27bf73aa8393bbee2251d6f80451ad17c784d0b135544483ad'
SOURCE_MANIFEST_SHA = '42d249e39660e7b9c2daf2210d8dba799af34eeaea6ffb763786ee19add046a4'
ENTRYPOINTS = {
    'D4.1': {'capture': 'tasks/D4.1/stage_code/rollout.py', 'score': 'tasks/D4.1/stage_code/score.py'},
    'D4.2': {'capture': 'tasks/D4.2/stage_code/rollout.py', 'score': 'tasks/D4.2/stage_code/score.py',
             'postprocess': 'src/caesrbench/tasks/d4_2_pneumatic/evaluate.py'},
    'D4.3': {'score': 'scripts/d4_3_pilot/score_worker.py', 'output_check': 'src/caesrbench/tasks/d4_3_cloth/protocol.py'},
    'D4.4': {'score': 'scripts/d4_4_pilot_v1/evaluate.py', 'output_check': 'tasks/D4.4/public/sdk.py'},
    'D4.5': {'capture': 'tasks/D4.5/stage_code/capture.py', 'score': 'tasks/D4.5/stage_code/score_capture.py',
             'postprocess': 'src/caesrbench/tasks/d4_common/current.py'},
}


def _task(task):
    if task not in TASKS:
        raise ContractError('Expected D4.1 through D4.5')
    return task


def _file(root, name, *, materialize_release_link=False):
    relative_path(name)
    root = Path(root).resolve()
    path = root / name
    if any(p.is_symlink() for p in (path, *path.parents) if p != root and p.is_relative_to(root)):
        if not (materialize_release_link and path.is_symlink() and path.resolve().is_relative_to(root / RELEASE) and path.resolve().is_file()):
            raise ContractError('Linked source member: ' + name)
    if not path.is_file() or not stat.S_ISREG(path.stat().st_mode):
        raise ContractError('Missing or nonregular source member: ' + name)
    return path


def _sha(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024**2), b''):
            h.update(block)
    return h.hexdigest()


def _identities(value):
    if isinstance(value, dict):
        if isinstance(value.get('path'), str) and isinstance(value.get('sha256'), str):
            yield value['path'], value['sha256']
        for child in value.values():
            yield from _identities(child)
    elif isinstance(value, list):
        for child in value:
            yield from _identities(child)


def profile_audit(task):
    """Report catalog targets and unresolved fields; never imply enforcement."""
    profile = load_profiles()[_task(task)]
    data = profile.data
    return {'profile_sha256': profile.sha256, 'target': data,
            'runtime_ready': False, 'unresolved': profile.blockers()}


def audit_sources(source_root: Path, *, source_commit: str, implementation_root: Path) -> dict:
    """Rehash selected D4 inputs; produce an explicit relocation/import plan.

    source_commit identifies the observed source checkout, not release provenance.
    Frozen manifests and actual file hashes bind the release bytes independently.
    Runtime payloads are deliberately NOT verified or imported by this operation.
    """
    root = Path(source_root).resolve()
    FileIdentity(SELECTOR, SELECTOR_SHA).verify(root)
    FileIdentity(RELEASE + '/release.json', RELEASE_SHA).verify(root)
    FileIdentity(RELEASE + '/source_manifest.json', SOURCE_MANIFEST_SHA).verify(root)
    selector = json.loads((root / SELECTOR).read_text())
    if (root / SELECTOR).parent.joinpath(selector['release']).resolve() != root / RELEASE / 'release.json':
        raise ContractError('Selector does not select the pinned release')
    release = json.loads((root / RELEASE / 'release.json').read_text())
    declared_sources = json.loads((root / RELEASE / 'source_manifest.json').read_text())['files']
    checked = {}
    rows = {}
    for task in TASKS:
        selected = [r for r in release['tasks'] if r['task'] == task]
        if len(selected) != 1 or selected[0]['root'] != f'tasks/{task}':
            raise ContractError('Release task root mismatch: ' + task)
        row = selected[0]
        base = f'{RELEASE}/tasks/{task}'
        public = RELEASE + '/' + row['public']
        expected_public = base + ('/public' if task in ('D4.3', 'D4.4') else '/package/public')
        if public != expected_public:
            raise ContractError('Unexpected public boundary')
        files = {}

        def add(name, role, expected=None):
            path = _file(root, name, materialize_release_link=True)
            if name not in checked:
                checked[name] = {'sha256': _sha(path), 'bytes': path.stat().st_size}
            item = dict(checked[name], role=role, destination=name)
            if path.is_symlink():
                item['materialize_from'] = path.resolve().relative_to(root).as_posix()
            if expected is not None and item['sha256'] != expected:
                raise ContractError('Declared hash mismatch: ' + name)
            if name in files and files[name]['role'] != role:
                raise ContractError('Public/private role overlap: ' + name)
            files[name] = item

        def inventory(directory, expected, role):
            actual = set()
            for path in sorted((root / directory).rglob('*')):
                if path.is_symlink():
                    raise ContractError('Linked inventory member: ' + str(path))
                if path.is_dir():
                    continue
                actual.add(path.relative_to(root / directory).as_posix())
            if actual != set(expected):
                raise ContractError('Inventory membership mismatch: ' + directory)
            for name, sha in expected.items():
                add(directory + '/' + name, role, sha)

        add(base + '/maintenance_manifest.json', 'private_metadata')
        manifest = json.loads((root / base / 'maintenance_manifest.json').read_text())
        if manifest['task_id'] != task:
            raise ContractError('Maintenance task mismatch')
        inventory(public, manifest['public_sha256'], 'public')
        private = base + ('/truth' if task == 'D4.3' else '/private' if task == 'D4.4' else '/package/private')
        inventory(private, manifest['private_sha256'], 'private_data')
        if manifest['stage_sha256']:
            inventory(base + '/stage_code', manifest['stage_sha256'], 'trusted_stage')
        config = base + ('/plan.json' if task in ('D4.3', 'D4.4') else '/task_config.json')
        add(config, 'private_metadata', manifest['config_sha256'])
        add(base + '/corpus.json', 'private_metadata', manifest['corpus_sha256'])
        add(RELEASE + '/' + row['admission'], 'historical_qualification', row['admission_sha256'])
        corpus = json.loads((root / base / 'corpus.json').read_text())
        # Reuse the authority's partition validator, with no candidate score rows.
        from caesrbench.tasks.c2_common.reporting import aggregate
        aggregate([], corpus)
        if corpus['task_id'] != task or len(corpus['demo_cases']) != 6:
            raise ContractError('Unexpected D4 corpus')
        for kind in ('design', 'extended_index'):
            identity = corpus[kind]
            add(RELEASE + '/' + identity['path'], 'private_provenance', identity['sha256'])
            if kind == 'design':
                design = json.loads((root / RELEASE / identity['path']).read_text())
                for sample in design['samples']:
                    for field in ('initial_state_identity', 'control_identity', 'history_identity', 'reference_identity'):
                        for name, sha in _identities(sample.get(field)):
                            if not name.startswith('artifacts/'):
                                raise ContractError('Unexpected design dependency')
                            add(RELEASE + '/' + name, 'private_provenance', sha)
        if task == 'D4.3':
            inventory(base + '/inputs', manifest['native_inputs_sha256'], 'private_input')
            for name in ('private_material_mapping.json', 'control_inventory.json'):
                add(base + '/' + name, 'private_metadata')
            # Authored controls are consumed by check_core_inputs, separately from derived inputs.
            for path in sorted((root / base / 'cases').rglob('*')):
                if path.is_file() or path.is_symlink():
                    add(path.relative_to(root).as_posix(), 'private_input')
        if task == 'D4.4':
            add(base + '/seccomp.bpf', 'runtime_metadata')
            add(base + '/runtime_manifest.json', 'runtime_metadata')
        comparisons = {}
        for name, sha in manifest.get('maintenance_sources', manifest['execution_sources']).items():
            if not name.startswith(('src/', 'scripts/')) or declared_sources.get(name) != sha:
                raise ContractError('Execution/source manifest disagreement: ' + name)
            add(RELEASE + '/' + name, 'controller_source', sha)
            main = _file(root, name)
            inherited = Path(implementation_root) / name
            comparisons[name] = {'release_sha256': sha, 'main_sha256': _sha(main),
                                 'inherited_sha256': _sha(inherited) if inherited.is_file() else None,
                                 'owner': 'shared_review_required' if not name.startswith(('src/caesrbench/tasks/d4_', 'scripts/d4_')) else 'D4',
                                 'action': 'retain_if_equal_else_explicit_review'}
        for name in ('release.json', 'source_manifest.json', 'controller_manifest.json'):
            add(RELEASE + '/' + name, 'private_metadata')
        add(SELECTOR, 'private_metadata', SELECTOR_SHA)
        runtime = RELEASE + '/' + row['runtime']
        runtime_manifest = runtime + '/runtime_manifest.json'
        add(runtime_manifest, 'runtime_metadata')
        runtime_data = json.loads((root / runtime_manifest).read_text())
        admission = json.loads((root / RELEASE / row['admission']).read_text())['identity']
        if admission['task'] != task or admission.get('config_sha256', admission.get('plan_sha256')) != manifest['config_sha256']:
            raise ContractError('Admission/config identity mismatch')
        for name, sha in admission['sources'].items():
            if files.get(RELEASE + '/' + name, {}).get('sha256') != sha:
                raise ContractError('Admission source mismatch: ' + name)
        if task in ('D4.1', 'D4.2', 'D4.5'):
            package_manifest = base + '/package/manifest.json'
            add(package_manifest, 'private_metadata', admission['package_sha256'])
            package_files = json.loads((root / package_manifest).read_text())['files']
            actual = {p[len(base + '/package/'):]: v['sha256'] for p, v in files.items()
                      if v['role'] in ('public', 'private_data')}
            if actual != package_files or admission['candidate_code']['stage_code'] != manifest['stage_sha256']:
                raise ContractError('Admission package/stage inventory mismatch')
            if admission['runtime_sha256'] != files[runtime_manifest]['sha256']:
                raise ContractError('Admission runtime manifest mismatch')
        else:
            if (admission['public'] != manifest['public_sha256'] or
                admission['corpus_sha256'] != manifest['corpus_sha256']):
                raise ContractError('Admission public/corpus identity mismatch')
            if task == 'D4.3':
                if admission['truth'] != manifest['private_sha256'] or admission['inputs'] != manifest['native_inputs_sha256']:
                    raise ContractError('Admission cloth input/truth mismatch')
                inventory(base + '/cases', admission['controls'], 'private_input')
                if admission['runtime_manifest'] != files[runtime_manifest]['sha256']:
                    raise ContractError('Admission runtime manifest mismatch')
            else:
                if admission['private'] != manifest['private_sha256']:
                    raise ContractError('Admission liquid reference mismatch')
                if (admission['runtime_manifest'] != files[base + '/runtime_manifest.json']['sha256'] or
                    admission['seccomp'] != files[base + '/seccomp.bpf']['sha256']):
                    raise ContractError('Admission liquid runtime/seccomp mismatch')
        contract = json.loads((root / public / 'contract.json').read_text())
        entries = {'contract': public + '/contract.json', 'corpus': base + '/corpus.json',
                   'config': config, **{k: RELEASE + '/' + v for k, v in ENTRYPOINTS[task].items()}}
        profile = load_profiles()[task]
        binding = TaskBinding(task, profile.sha256, source_commit,
                              FileIdentity(SELECTOR, SELECTOR_SHA), FileIdentity(RELEASE + '/release.json', RELEASE_SHA),
                              tuple(FileIdentity(p, v['sha256']) for p, v in sorted(files.items()) if v['role'] == 'public'),
                              tuple(FileIdentity(p, v['sha256']) for p, v in sorted(files.items()) if v['role'] != 'public'), entries)
        rows[task] = {'binding': binding_dict(binding), 'public_root': public,
                      'contract': contract, 'corpus': corpus, 'source_release_row': row,
                      'files': dict(sorted(files.items())), 'source_comparison': comparisons,
                      'runtime': {'path': runtime, 'manifest': runtime_manifest,
                                  'manifest_sha256': files[runtime_manifest]['sha256'],
                                  'declared_payload_files': len(runtime_data.get('files', {})),
                                  'payload_verified': False, 'copied': False,
                                  'import_rule': 'Restore manifest-declared runtime payload with explicit symlink policy; verify closure and 24 GiB preparation peak.'},
                      'profile_audit': profile_audit(task), 'runtime_ready': False,
                      'source_qualification': 'historical engineering release only; no Harbor or model qualification',
                      'blocked': ['Runtime payload and installed dependency closure unverified.',
                                  'Source contracts retain 6000 seconds and old hardware; new contract identity required.',
                                  'Artifact execution SPI and trusted lifecycle/result receipts not open.']}
    return {'schema': 'd4-preparation-audit-v1', 'source_commit': source_commit,
            'source_commit_scope': 'Observed checkout HEAD; release content bound by manifests, not inferred from HEAD.',
            'schema_version': '0.1.0-draft', 'tasks': rows, 'runtime_ready': False,
            'model_calls': 0, 'backend': 'model-free-local', 'model': None}


def binding_dict(binding):
    """Keep legacy callers while preserving all central v0.2 identity fields."""
    return binding.to_dict()


def binding_from_dict(value):
    return TaskBinding.from_dict(value)


def prepare_public_source(binding: TaskBinding, root: Path, public_root: str, destination: Path):
    """Copy ONLY hashed source-public bytes to an empty maintainer staging area.

    This is not an executable Harbor export: historical budgets remain intact.
    Private corpus, runtime manifests and bindings must not be exported alongside it.
    """
    _task(binding.task_id)
    relative_path(public_root)
    expected = f'{RELEASE}/tasks/{binding.task_id}/' + ('public' if binding.task_id in ('D4.3', 'D4.4') else 'package/public')
    if public_root != expected:
        raise ContractError('Unexpected public root')
    destination = Path(destination).absolute()
    if any(p.is_symlink() for p in (destination, *destination.parents)):
        raise ContractError('Linked destination')
    root = Path(root).resolve()
    if destination.resolve().is_relative_to(root) or root.is_relative_to(destination.resolve()):
        raise ContractError('Source and destination overlap')
    if destination.exists():
        raise ContractError('Use an absent destination')
    names = []
    for f in binding.public_files:
        if not f.path.startswith(public_root + '/'):
            raise ContractError('Public file outside task public boundary')
        f.verify(root)
        names.append((f, f.path[len(public_root) + 1:]))
    destination.mkdir(parents=True, mode=0o700)
    try:
        for f, name in names:
            output = destination / name
            output.parent.mkdir(parents=True, exist_ok=True)
            with (root / f.path).open('rb') as src, output.open('xb') as dst:
                shutil.copyfileobj(src, dst)
            FileIdentity(name, f.sha256).verify(destination)
    except BaseException:
        shutil.rmtree(destination)
        raise
    return tuple(FileIdentity(name, f.sha256) for f, name in names)


def validate_submission(task: str, artifact: Path) -> ValidationResult:
    """Original package legality only. No execution, acceptance or freezing."""
    _task(task)
    from caesrbench.tasks.c2_common.submission import check
    try:
        result = check(artifact, kind='python_batch' if task == 'D4.3' else 'command',
                       schema_version=None if task == 'D4.4' else '1.0')
    except (ValueError, OSError, UnicodeError) as exc:
        return ValidationResult(False, (str(exc),), ())
    return ValidationResult(True, (), tuple(FileIdentity(p, sha) for p, sha in result['files'].items()))


def score_cloth_capture(prediction: Path, reference: Path, *, tail_fraction=.25) -> dict:
    """Original D4.3 data contract/metric, without the old batch launcher."""
    import zipfile
    from caesrbench.tasks.d4_3_cloth.protocol import load_prediction, metrics
    from caesrbench.tasks.c2_common.evaluation_support import reference_checked
    from caesrbench.tasks.d4_common.observable_metric import invalid
    truth = reference_checked('D4.3', 'bound_case', reference, load_prediction)
    try:
        pred = load_prediction(prediction)
    except (ValueError, OSError, KeyError, EOFError, zipfile.BadZipFile) as exc:
        return dict(valid=False, **invalid(289, tail_fraction),
                    failure_kind='submission_invalid', error=f'{type(exc).__name__}: {exc}')
    return dict(valid=True, **metrics(pred, truth, tail_fraction=tail_fraction))


def score_pneumatic_capture(prediction: Path, reference: Path, top, query, *, tail_fraction=.25) -> dict:
    """Original D4.2 metric; broken truth raises instead of becoming candidate zero."""
    from caesrbench.tasks.d4_2_pneumatic.evaluate import evaluate_file
    return evaluate_file(prediction, reference, top, query, tail_fraction=tail_fraction)


def _native_rows(report):
    payload = report.get('evaluation', report)
    metric = payload.get('continuous_metric', payload)
    rows = metric.get('cases', payload.get('cases'))
    if not isinstance(rows, (list, dict)):
        rows = metric.get('results', payload.get('results', []))
    return [dict(r, case=k) for k, r in rows.items()] if isinstance(rows, dict) else rows


def gate_native_report(task: str, report: dict, corpus: dict, *, case_lifecycle: dict) -> dict:
    """Gate diagnostic native scores using shared trusted case/cleanup primitives.

    case_lifecycle comes from the trusted controller, never from candidate output.
    This fixture-ready projection does not authenticate receipts or dispatch stages.
    All output (including raw native evidence) remains maintainer-only.
    """
    from caesrbench.harbor.results import CaseReport, gate_cases
    from caesrbench.tasks.c2_common.reporting import INFRA
    if set(case_lifecycle) - set(corpus['cases']):
        raise ContractError('Lifecycle contains an undeclared case')
    result = summarize_native_report(task, report, corpus)
    rows = []
    payload = report.get('evaluation', report)
    metric = payload.get('continuous_metric', payload)
    infra = any(c.get('status') in INFRA for c in (report, payload, metric))
    for row in _native_rows(report):
        case = row.get('case', row.get('case_id'))
        lifecycle = case_lifecycle.get(case, {})
        status = lifecycle.get('status', 'incomplete')
        if infra or row.get('status') in INFRA or row.get('failure_category', row.get('error_category')) in INFRA:
            status = 'infrastructure_error'
        elif row.get('valid') is False and status == 'evaluated':
            # The C2 contract explicitly scores invalid case output as zero.
            status = 'task_failed'
        rows.append(CaseReport.from_dict(dict(task_id=task, case_id=case, status=status,
                    cleanup_confirmed=lifecycle.get('cleanup_confirmed'), scores={},
                    raw_report=row, evidence=lifecycle.get('evidence', []))))
    gate = gate_cases(task_id=task, expected_case_ids=corpus['cases'], reports=rows)
    result['result_gate'] = gate.data
    if not gate.score_eligible:
        result['primary_score'] = None
        result['task_verdict'] = None
        result['scores'] = {name: {group: None for group in columns} for name, columns in result['scores'].items()}
    return result


def summarize_native_report(task: str, report: dict, corpus: dict) -> dict:
    """Maintainer-side result projection; trusted provenance is a caller obligation.

    Reuses native aggregation and D4.2 verdict calculation. Returns no lifecycle
    receipt or qualification, and does not label this as an EvaluationResult SPI.
    """
    _task(task)
    if corpus.get('task_id') != task:
        raise ContractError('Task/corpus mismatch')
    from caesrbench.tasks.c2_common.reporting import attach_scores
    native = deepcopy(report)
    value = attach_scores(deepcopy(report), corpus, task_id=task)
    coverage = value['coverage']
    rows = _native_rows(value)
    verdict = None
    if coverage['complete_corpus']:
        if task == 'D4.2':
            from caesrbench.tasks.d4_2_pneumatic.evaluate import aggregate
            # Mirrors finalize_result's family mapping and 0..1 -> percent conversion.
            pneumatic = aggregate([dict(case=r['case'], family=r['case'].rsplit('_', 1)[0],
                                         passed=r['passed'], score=r['score'] * 100) for r in rows], corpus['cases'])
            verdict = {k: pneumatic[k] for k in ('passed', 'success_fraction', 'families')}
        elif task == 'D4.5':
            if any(type(r.get('valid')) is not bool or (r['valid'] and type(r.get('details', {}).get('successful')) is not bool) for r in rows):
                raise ContractError('Gyro case validity and success must be explicit booleans')
            count = sum(bool(r.get('details', {}).get('successful')) for r in rows)
            verdict = {'successful_cases': count, 'successful': all(r['valid'] for r in rows) and count >= 10}
    return {'task_id': task, 'native_report': native, 'scores': value['scores'],
            'primary_metric': value['primary_metric'], 'primary_score': value['primary_score'],
            'score_units': value['score_units'], 'coverage': coverage, 'task_verdict': verdict,
            'runtime_verified': False, 'qualification': 'model-free report projection only'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-root', type=Path, required=True)
    parser.add_argument('--source-commit', required=True)
    parser.add_argument('--implementation-root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = audit_sources(args.source_root, source_commit=args.source_commit, implementation_root=args.implementation_root)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + '\n')
    print(json.dumps({t: {'files': len(v['files']), 'bytes': sum(f['bytes'] for f in v['files'].values()),
                         'runtime_ready': False} for t, v in result['tasks'].items()}, indent=2))


if __name__ == '__main__':
    main()
