"""D3 preparation tools, deliberately not a runnable DimensionAdapter.

Only pinned local release files are read. Staging preserves historical bytes;
public exports and submission inspection here are SOURCE fixtures, not CUDA /
3600-second Harbor packages. No launcher, Blender, Pod, or model is invoked.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from caesrbench.harbor import SCHEMA_VERSION
from caesrbench.harbor.adapters import ValidationResult
from caesrbench.harbor.registry import load_profiles
from caesrbench.harbor.results import CaseReport
from caesrbench.harbor.schema import ContractError, FileIdentity, TaskBinding, relative_path, digest

TASKS = tuple(f'D3.{i}' for i in range(1, 6))
RELEASE = 'c1-scoped-qualified-20261105'
SELECTOR = 'doc/implementation/tasks/C1_CURRENT.json'
PINS = {
    'release.json': '207e1421c365d678375262c8360d2162913207007af6646fea7706c9ba7f0ad9',
    'inventory.json': '442d67c10b66f2b7642f9b1672afb3808e7852fa0ac8f61b73dfb2173ba11e04',
    'task-selection.json': 'd6971452aefd21b5f249abbf3a777561550a5bd8dec02f5ace859ea7d47863b3',
    'reference-binding.json': 'fb8c8148b703efed136e3bcc38135e8bb5f118d66b65b71b54a6b5324d5144cc',
}
SELECTOR_SHA = 'afac09e0f82caa0f301a8de4309e3abe94c7ec8817e846468c9e3b4e20cdd874'
# This is the static submission inspector's reviewed, stdlib-only closure.
# Runtime capture/judge closures are inventoried separately, never implicitly run.
VALIDATOR_FILES = (
    '__init__.py', 'runtime/d3_construction_submission.py',
    'domains/construction_artifact.py', 'domains/construction_camera.py',
    'domains/mesh_scene.py', 'domains/camera_projection.py', 'domains/scene_limits.py',
    'tasks/c1_scoring.py', 'tasks/d3_construction/__init__.py', 'tasks/d3_construction/contract.py',
    'tasks/d3_construction/dress.py', 'tasks/d3_construction/dress_reconstruction_policy.py',
    'tasks/d3_construction/horse_contract.py', 'tasks/d3_construction/horse_images.py',
    'tasks/d3_construction/landscape_policy.py', 'tasks/d3_construction/evaluation_schedule.py',
    'tasks/d3_construction/landscape_requirements_v2.json',
    'tasks/d3_construction/reference_orientation.py',
    'tasks/d3_construction/reference_appearance_policy.py',
    'tasks/d3_construction/reference_appearance_scoring.py',
)
METRICS = dict(zip(TASKS, ('c1-reference-appearance-v2', 'c1-reference-appearance-v2',
    'd3-robot-observable-exterior-v2', 'd3-dress-reference-reconstruction-v2', 'd3-horse-images-policy-v3')))


def sha(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _read(path: Path):
    return json.loads(path.read_text())


def _file(root: Path, path: str, expected: str) -> dict:
    identity = FileIdentity(path, expected)
    identity.verify(root)
    return dict(path=path, sha256=expected, bytes=(root / path).stat().st_size)


def _runtime_paths(inventory, runtime):
    prefix = runtime + '/src/caesrbench/'
    return sorted(p for p in inventory if p.startswith(prefix) and (
        p[len(prefix):].startswith(('tasks/d3_construction/', 'runtime/d3_', 'domains/construction_'))
        or p[len(prefix):] in VALIDATOR_FILES
        or p[len(prefix):] == 'tasks/c1_scoring_adapters.py'))


def inspect_profiles() -> dict:
    """Dimension assertions beyond the generic schema; retain every unknown."""
    result = {}
    profiles = load_profiles()
    for task, samples in zip(TASKS, (64, 256, 64, 32, 64)):
        p = profiles[task]
        d = p.data
        issues = []
        expected_render = dict(blender_version='4.5.3', device='CUDA', samples=samples,
                               resolution=[512, 512], denoise=False, adaptive_sampling=False)
        if task in TASKS[:2]:
            expected_render['component_samples'] = 256
        for key, value in expected_render.items():
            if d['render'].get(key) != value:
                issues.append(f'render.{key} must be {value!r}')
        limit = (4 * 1024**3 if task == 'D3.5' else 512 * 1024**2)
        if d['limits'].get('submission_bytes') != limit:
            issues.append('Incorrect target submission byte limit')
        active = []
        for stage in p.stages:
            s = stage.data
            if s['kind'] not in ('development', 'capture', 'judge'):
                continue
            expected = dict(cpu_request=8 if s['kind'] == 'development' else 4,
                cpu_limit=8 if s['kind'] == 'development' else 4,
                memory_request_mib=32768, memory_limit_mib=32768,
                gpu_count=0 if s['kind'] == 'judge' else 1,
                gpu_types=[] if s['kind'] == 'judge' else ['H100 80GB'],
                workspace_mib=65536, runtime_mib=8192)
            if s['resources'] != expected:
                issues.append(f"{s['stage_id']}: resource mismatch")
            seconds = {'development': 3600, 'capture': 1200, 'judge': 1800}[s['kind']]
            if s['active_seconds'] != seconds or s['budget_scope'] != s['kind'] or s['concurrency'] != 1:
                issues.append(f"{s['stage_id']}: time/scope/concurrency mismatch")
            active.append({k: s[k] for k in ('stage_id', 'kind', 'depends_on', 'resource_group',
                                             'budget_scope', 'active_seconds', 'concurrency', 'resources')})
        expected_ids = (['development', 'capture_geometry', 'capture_appearance', 'judge']
                        if task in TASKS[:2] else ['development', 'capture_native', 'judge'])
        if [s['stage_id'] for s in active] != expected_ids:
            issues.append('Unexpected active stage sequence')
        result[task] = dict(profile_sha256=p.sha256, issues=issues, active_stages=active,
            limits=d['limits'], render=d['render'], topology=d['topology'],
            optional_stages=d.get('optional_stages', []), unresolved=p.blockers(), observed=d['observed'])
    return result


def audit_source(source_root: Path, inherited_root: Path) -> dict:
    """Verify selected allowlists byte-for-byte; return a portable staging lock."""
    source_root = source_root.resolve()
    release = source_root / 'releases' / RELEASE
    if (source_root / 'releases/c1-current').resolve() != release.resolve():
        raise ContractError('C1 current changed; explicit source rebind required')
    selector = _file(source_root, SELECTOR, SELECTOR_SHA)
    for path, expected in PINS.items():
        _file(release, path, expected)
    selected = {t['task']: t for t in _read(release / 'task-selection.json')['tasks']}
    current = {t['task_id']: t for t in _read(source_root / SELECTOR)['tasks']}
    inventory = _read(release / 'inventory.json')
    references = _read(release / 'reference-binding.json')
    profiles = load_profiles()
    records = {}

    def add(path, visibility, owner, purpose):
        relative_path(path)
        expected = PINS.get(path) or inventory[path]['sha256']
        if path not in records:
            records[path] = dict(_file(release, path, expected), visibility=visibility,
                owner=owner, purpose=purpose, destination='release/' + path)
        elif records[path]['visibility'] != visibility:
            raise ContractError(f'Conflicting visibility: {path}')
        return path

    for path in PINS:
        add(path, 'maintainer', 'shared', 'source identity; never an agent mount')
    for path in ('tools/grade.py', 'tools/score_d3.py', 'tools/public_binding.py',
                 'dependency-audit.json', 'readiness.json'):
        add(path, 'maintainer', 'shared', 'entrypoint/dependency evidence; not executed')
    tasks = {}
    for task in TASKS:
        t = selected[task]
        expected_runtime = 'components/d31-d32/runtime' if task in TASKS[:2] else 'source'
        if (t['grader_runtime'] != expected_runtime or t['profile'] != profiles[task].data['profile']
                or current[task]['profile'] != t['profile']
                or current[task]['grader_runtime'] != expected_runtime
                or t['measurement_version'] != METRICS[task]):
            raise ContractError(f'{task}: release/selector/profile/route mismatch')
        public, private = [], []
        for field, paths in (('public', public), ('private', private)):
            root = relative_path(t[field])
            # Exact source allowlists. Extra files cannot silently become public.
            actual = {p.relative_to(release / root).as_posix() for p in (release / root).rglob('*')
                      if p.is_file() or p.is_symlink()}
            if actual != set(t[field + '_files']):
                raise ContractError(f'{task}: {field} inventory membership changed')
            for name, expected in sorted(t[field + '_files'].items()):
                path = root + '/' + relative_path(name)
                if inventory[path]['sha256'] != expected:
                    raise ContractError(f'{task}: selection/inventory hash mismatch: {path}')
                paths.append(add(path, field, 'D3', f'{task} selected {field} input'))
        reference = references[task]
        for name, expected in reference['files'].items():
            path = relative_path(reference['path']) + '/' + relative_path(name)
            if path not in private or records[path]['sha256'] != expected:
                raise ContractError(f'{task}: reference binding mismatch: {path}')
        support = [add(p, 'private', 'shared', f'{task} licensed numerical support') for p in t['support']]
        runtime_paths = _runtime_paths(inventory, expected_runtime)
        runtime = []
        for path in runtime_paths:
            record_path = add(path, 'runtime', 'D3' if '/tasks/d3_construction/' in path else 'shared',
                              'reviewed source candidate; dynamic capture/judge closure not certified')
            runtime.append(record_path)
        # Controller/acceptance source is separate from D3.1/2 grading source.
        validator = []
        for name in VALIDATOR_FILES:
            validator.append(add('source/src/caesrbench/' + name, 'runtime',
                'D3' if name.startswith('tasks/d3_construction/') else 'shared',
                'static source-submission validator closure'))
        report = add(f'validation/grading/{task}/stages/judge/results/report.json',
                     'historical_evidence', 'D3', 'source-format conversion fixture; no Harbor qualification')
        contract = _read(release / t['public'] / 'scene_contract.json')
        schedule = release / t['public'] / 'evaluation_schedule.json'
        query_count = len(_read(schedule)['queries']) if schedule.exists() else None
        tasks[task] = dict(selection={k: v for k, v in t.items() if k not in ('public_files', 'private_files')},
            public=public, private=private, support=support, runtime=runtime, validator=validator,
            historical_report=report, evaluation_unit=dict(developments=1, submissions=1, cases=1,
                query_count=query_count, query_entry='horse_contract.queries' if query_count is None else 'evaluation_schedule.json',
                meaning='one constructed scene; all scheduled queries evaluated together'),
            source_contract=dict(profile=contract['profile'], limits=contract['limits'], render=contract['render'],
                components=len(contract['components']), controls=len(contract['controls'])),
            source_engineering=current[task]['engineering_status'],
            source_model_runs=current[task]['agent_runs'],
            source_scientific=contract['category_scoring'].get('qualification'),
            harbor_runtime_ready=False, harbor_qualification='not_evaluated')
    # Record three distinct source identities; never select by main-tree HEAD alone.
    for record in records.values():
        if record['visibility'] != 'runtime':
            continue
        path = record['path'].split('/src/caesrbench/', 1)[1]
        corresponding = 'src/caesrbench/' + path
        for name, root in [('main', source_root), ('inherited', inherited_root)]:
            p = root / corresponding
            record[name + '_sha256'] = sha(p) if p.is_file() else None
    return dict(version='d3-preparation-v1', schema_version=SCHEMA_VERSION,
        audited_utc=datetime.now(timezone.utc).isoformat(), release_id=RELEASE,
        source_commit=subprocess.check_output(['git', '-C', str(source_root), 'rev-parse', 'HEAD'], text=True).strip(),
        base_commit=subprocess.check_output(['git', '-C', str(inherited_root), 'rev-parse', 'HEAD'], text=True).strip(),
        source_root=str(source_root), source_commit_role='observed main HEAD; release bytes are identified by file hashes',
        selector=selector, files=list(records.values()), tasks=tasks,
        profiles=inspect_profiles(), model_calls=0, model=None, backend='model_free_local_filesystem',
        runtime_ready=False, runtime_dependencies=dict(blender='4.5.3 LTS; binary not restored or executed',
            python='source requires Python 3.12; static stdlib inspection records actual interpreter separately',
            capture_judge='dynamic payloads, pinned numerical packages and trusted backend not restored/validated'))


def stage_source(audit: dict, source_root: Path, destination: Path, *, reuse_verified=False):
    """Restore only hashed allowed files into a new maintainer-only source fixture."""
    D3SourcePackage(destination, audit)  # Validate the lock/path mapping before any copy.
    if destination.exists() or destination.is_symlink():
        if not reuse_verified or destination.is_symlink():
            raise ContractError('Staging destination must be new or explicitly reused after verification')
        existing = D3SourcePackage.from_directory(destination)
        if existing.audit != audit:
            raise ContractError('Existing source lock differs; use a new staging destination')
        return dict(existing.verify(), reused=True)
    release = source_root.resolve() / 'releases' / audit['release_id']
    files = audit['files']
    # Complete preflight before writing any files; never follow source aliases.
    for record in files:
        FileIdentity(record['path'], record['sha256']).verify(release)
        relative_path(record['destination'])
    s = audit['selector']
    FileIdentity(s['path'], s['sha256']).verify(source_root)
    destination.mkdir(parents=True, mode=0o700)
    target = destination / 'selector.json'
    shutil.copyfile(source_root / s['path'], target)
    for record in files:
        target = destination / record['destination']
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(release / record['path'], target)
        FileIdentity(record['destination'], record['sha256']).verify(destination)
    (destination / 'd3-source-lock.json').write_text(json.dumps(audit, indent=2) + '\n')
    return dict(D3SourcePackage.from_directory(destination).verify(), reused=False)


class D3SourcePackage:
    """Portable, fail-closed source fixtures. Does not implement runtime SPI."""
    def __init__(self, root: Path, audit: dict):
        self.root = root.resolve()
        self.audit = deepcopy(audit)
        if audit.get('version') != 'd3-preparation-v1' or audit.get('release_id') != RELEASE:
            raise ContractError('Unsupported D3 source lock')
        self.records = {r['path']: r for r in audit['files']}
        if len(self.records) != len(audit['files']):
            raise ContractError('Duplicate source lock path')
        for record in self.records.values():
            relative_path(record['path'])
            if record['destination'] != 'release/' + record['path']:
                raise ContractError('Source lock path mapping changed')
        for path, expected in PINS.items():
            if self.records.get(path, {}).get('sha256') != expected:
                raise ContractError('Pinned release identity changed')
        if audit['selector']['sha256'] != SELECTOR_SHA or set(audit['tasks']) != set(TASKS):
            raise ContractError('Source selector/task set changed')
        for task in TASKS:
            t = audit['tasks'][task]
            prefix = f'cases/{task}/public/'
            if t['selection']['public'] != prefix.rstrip('/') or any(
                    not p.startswith(prefix) or self.records[p]['visibility'] != 'public' for p in t['public']):
                raise ContractError('Source public boundary changed')

    @classmethod
    def from_directory(cls, root: Path):
        root = Path(root)
        lock = root / 'd3-source-lock.json'
        if root.is_symlink() or not root.is_dir() or lock.is_symlink() or not lock.is_file():
            raise ContractError(f'Missing/unsafe D3 source package: {root}; stage an explicit source lock first')
        return cls(root, _read(lock))

    def verify(self) -> dict:
        """Verify every staged input, including historical fixtures and runtime."""
        FileIdentity('selector.json', SELECTOR_SHA).verify(self.root)
        for path in PINS:
            self._identity(path).verify(self.root)
        inventory = _read(self.root / 'release/inventory.json')
        selected = {t['task']: t for t in _read(self.root / 'release/task-selection.json')['tasks']}
        expected_paths = set(PINS) | {'tools/grade.py', 'tools/score_d3.py', 'tools/public_binding.py',
                                     'dependency-audit.json', 'readiness.json'}
        for task in TASKS:
            row, selection = self.audit['tasks'][task], selected[task]
            if row['selection'] != {k: v for k, v in selection.items() if k not in ('public_files', 'private_files')}:
                raise ContractError(f'Source selection changed: {task}')
            groups = {field: [selection[field] + '/' + name for name in sorted(selection[field + '_files'])]
                      for field in ('public', 'private')}
            groups.update(support=selection['support'], runtime=_runtime_paths(inventory, selection['grader_runtime']),
                          validator=['source/src/caesrbench/' + name for name in VALIDATOR_FILES])
            for field, paths in groups.items():
                if row[field] != paths:
                    raise ContractError(f'Source allowlist changed: {task}/{field}')
                expected_paths.update(paths)
            report = f'validation/grading/{task}/stages/judge/results/report.json'
            if row['historical_report'] != report:
                raise ContractError(f'Source report path changed: {task}')
            expected_paths.add(report)
        if set(self.records) != expected_paths:
            raise ContractError('Source package file set differs from pinned selection')
        for path, record in self.records.items():
            expected = PINS.get(path) or inventory.get(path, {}).get('sha256')
            if record['sha256'] != expected:
                raise ContractError(f'Source lock differs from pinned inventory: {path}')
            self._identity(path).verify(self.root)
            if (self.root / record['destination']).stat().st_size != record['bytes']:
                raise ContractError(f'Source byte count changed: {path}')
        for task in TASKS:
            self.binding(task)  # also reject stale target profiles
        return dict(status='source_package_verified', files=len(self.records),
                    bytes=sum(r['bytes'] for r in self.records.values()),
                    source_lock_sha256=digest(self.audit), runtime_ready=False)

    def _identity(self, path):
        r = self.records[path]
        return FileIdentity(r['destination'], r['sha256'])

    def binding(self, task: str) -> TaskBinding:
        if task not in TASKS:
            raise ContractError('Expected a D3 task')
        t = self.audit['tasks'][task]
        profile = load_profiles()[task]
        if profile.sha256 != self.audit['profiles'][task]['profile_sha256']:
            raise ContractError('Target profile changed; source lock must be rebound')
        public = tuple(self._identity(p) for p in t['public'])
        # Current TaskBinding has only public/private: trusted runtime entries are
        # non-public here, and retain a separate runtime inventory in the lock.
        nonpublic = sorted(set(t['private'] + t['support'] + t['runtime'] + t['validator']
                              + ['tools/score_d3.py', 'task-selection.json', 'reference-binding.json']))
        return TaskBinding(task_id=task, profile_sha256=profile.sha256,
            source_commit=self.audit['source_commit'],
            selector=FileIdentity('selector.json', self.audit['selector']['sha256']),
            release_manifest=self._identity('release.json'), public_files=public,
            private_files=tuple(self._identity(p) for p in nonpublic),
            entrypoints=dict(instruction='release/' + t['selection']['public'] + '/TASK.md',
                source_grade='release/tools/score_d3.py',
                source_inspect='release/source/src/caesrbench/runtime/d3_construction_submission.py'))

    def bindings(self):
        return tuple(self.binding(t) for t in TASKS)

    def prepare_source_public(self, task: str, destination: Path):
        """Byte-identical source public package, explicitly NOT a Harbor export."""
        binding = self.binding(task)
        if destination.exists() or destination.is_symlink():
            raise ContractError('Public destination must be new')
        for f in (binding.selector, binding.release_manifest, self._identity('task-selection.json'),
                  *binding.public_files):
            f.verify(self.root)
        prefix = 'release/' + self.audit['tasks'][task]['selection']['public'] + '/'
        destination.mkdir(parents=True)
        exported = []
        for f in binding.public_files:
            if not f.path.startswith(prefix):
                raise ContractError('Public member outside selected public root')
            path = relative_path(f.path[len(prefix):])
            target = destination / path
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(self.root / f.path, target)
            identity = FileIdentity(path, f.sha256)
            identity.verify(destination)
            exported.append(identity)
        return tuple(exported)

    def inspect_source_submission(self, task: str, artifact: Path) -> ValidationResult:
        """Call the original static inspector with original contract and limits.

        This is a model-free compatibility check, never trusted acceptance and
        never target-limit validation. Blender parses the scene only in the later
        capture worker; a static success does not certify scene contents.
        """
        self.binding(task)
        t = self.audit['tasks'][task]
        source_prefix = 'source/src/caesrbench/'
        source_records = [p for p in self.records if p.startswith(source_prefix)]
        source_root = self.root / 'release/source/src'
        actual = {p.relative_to(self.root / 'release').as_posix() for p in source_root.rglob('*')
                  if p.suffix in ('.py', '.json') and (p.is_file() or p.is_symlink())}
        expected = {p for p in source_records if Path(p).suffix in ('.py', '.json')}
        if actual != expected:
            raise ContractError('Unexpected/missing executable source member')
        for path in source_records:
            self._identity(path).verify(self.root)
        contract_path = t['selection']['public'] + '/scene_contract.json'
        self._identity(contract_path).verify(self.root)
        # -I -S removes author PYTHONPATH, editable installs and sitecustomize.
        # This executes only pinned trusted code; it does not import the artifact.
        code = '''import json,sys
sys.path.insert(0,sys.argv[1])
from caesrbench.runtime.d3_construction_submission import inspect_package
from caesrbench.tasks.d3_construction.contract import read_json
try:
    receipt=inspect_package(sys.argv[3],read_json(sys.argv[2]))
except (ValueError,OSError,KeyError,TypeError) as exc:
    print(json.dumps(dict(valid=False,reason=str(exc))))
else:
    print(json.dumps(dict(valid=True,receipt=receipt)))
'''
        command = [sys.executable, '-I', '-S', '-B', '-c', code,
                   str(self.root / 'release/source/src'), str(self.root / 'release' / contract_path),
                   str(artifact.absolute())]
        with tempfile.TemporaryDirectory(prefix='d3-validator-pycache-') as cache:
            command[1:1] = ['-X', 'pycache_prefix=' + cache]
            proc = subprocess.run(command, text=True, capture_output=True, timeout=120,
                                  cwd=self.root, env={})
        if proc.returncode:
            raise ContractError('Pinned source validator failed: ' + proc.stderr[-2000:])
        result = json.loads(proc.stdout)
        if not result['valid']:
            return ValidationResult(False, (result['reason'],), ())
        return ValidationResult(True, (), tuple(FileIdentity(p, h)
                                for p, h in sorted(result['receipt']['files'].items())))


def decode_source_score(task: str, report: dict) -> dict:
    """Decode trusted raw judge formats; NOT a lifecycle-validated Harbor reward.

    Callers must separately verify acceptance/capture/cleanup identities before
    emitting any official result. Keep raw qualifications as source metadata.
    """
    if task not in TASKS or report.get('task_id') != task:
        raise ContractError('D3 score task identity mismatch')
    expected_metric = METRICS[task] if task in TASKS[:2] else 'c1-three-category-v1'
    if report.get('metric_version') != expected_metric:
        raise ContractError('D3 metric identity mismatch')
    if task in TASKS[:2]:
        row = report
        if row.get('report_schema') != 'c1-reference-appearance-score-v1':
            raise ContractError('Expected fixed-component appearance report')
        complete = row.get('coverage_complete') is True and row.get('errors') == []
        valid = row.get('evaluation_status') == 'evaluated' and row.get('qualification_status') == 'qualified'
    else:
        measurement = (report.get('legacy_scoring', {}).get('version') if task == 'D3.5'
                       else report.get('version'))
        if measurement != METRICS[task]:
            raise ContractError('D3 measurement version mismatch')
        row = report.get('category_scoring', {})
        if (row.get('report_schema') != 'c1-score-only-v1' or row.get('task_id') != task
                or row.get('version') != 'c1-three-category-v1'):
            raise ContractError('Expected task-bound C1 score-only report')
        complete = (row.get('complete') is True and row.get('coverage_complete') is True
                    and row.get('missing_leaves') == [])
        valid = row.get('artifact_valid') is True and row.get('evaluation_status') == 'evaluated'
    score = row.get('score')
    if score is not None and (type(score) not in (float, int) or not math.isfinite(score) or not 0 <= score <= 100):
        raise ContractError('Expected finite score in [0,100] or null')
    ready = complete and valid and score is not None
    return dict(task_id=task, status='decoded' if ready else 'incomplete',
        score=score if ready else None, unit='points / 100', coverage_complete=complete,
        source_report=deepcopy(report), harbor_runtime_ready=False, harbor_qualification='not_evaluated')



def source_case_report(task: str, report: dict, *, stage_status: str,
                       cleanup_confirmed: bool | None, evidence: list) -> CaseReport:
    """Bridge trusted source reports to the shared result gate for fixture tests.

    Controller stage status and cleanup must be supplied separately; a numeric
    report alone is never proof of execution or cleanup. This function does not
    authenticate receipts and cannot be used as runtime adapter acceptance.
    """
    if task not in TASKS:
        raise ContractError('Expected a D3 task')
    score = None
    if stage_status == 'evaluated':
        decoded = decode_source_score(task, report)
        score = decoded['score']
        if decoded['status'] != 'decoded':
            stage_status = 'incomplete'
    return CaseReport.from_dict(dict(task_id=task, case_id=task, status=stage_status,
        cleanup_confirmed=cleanup_confirmed, scores={'c1_score': dict(value=score, unit='points / 100')},
        raw_report=deepcopy(report), evidence=evidence))



def cuda_component_proposal(package: D3SourcePackage, task: str) -> dict:
    """Versioned task-side design fixture, NOT a runtime contract or public export.

    Retain all measurement/alignment settings; only the two renderer devices and
    the target's qualification change. Shared payload/generator identities remain
    explicitly unbuilt, so an old CPU component cannot stand in for this target.
    """
    if task not in TASKS[:2]:
        raise ContractError('Fixed-component CUDA proposal applies only to D3.1/2')
    binding = package.binding(task)
    row = package.audit['tasks'][task]
    public = row['selection']['public']
    for name in ('scene_contract.json', 'reference_appearance_policy.json'):
        package._identity(public + '/' + name).verify(package.root)
    contract = _read(package.root / 'release' / public / 'scene_contract.json')
    policy = _read(package.root / 'release' / public / 'reference_appearance_policy.json')
    if policy != contract['category_scoring']['reference_appearance_policy']:
        raise ContractError('Source appearance policies disagree')
    if (policy['metric_version'] != 'c1-reference-appearance-v2'
            or policy['render']['device'] != 'CPU' or policy['render']['samples'] != 256
            or policy['alignment']['revision'] != 'c1-declared-component-frame-v1'
            or policy['alignment']['rotation_optimization'] is not False
            or policy['alignment']['dense_refinement']['enabled_categories'] != []):
        raise ContractError('Unexpected fixed CPU/declared-orientation source')
    runtime = {p: package.records[p]['sha256'] for p in row['runtime']}
    for p in runtime:
        package._identity(p).verify(package.root)
    candidate_policy = deepcopy(policy)
    candidate_policy['render']['device'] = 'CUDA'
    candidate_policy['qualification_status'] = 'experimental'
    scene_render = dict(contract['render'], device='CUDA')
    result = dict(version='d3-component-cuda-design-v1', task_id=task,
        candidate_id=task.lower() + '-harbor-cuda-static-draft-v1',
        target_profile_sha256=binding.profile_sha256,
        source_contract=package.records[public + '/scene_contract.json']['sha256'],
        source_policy=package.records[public + '/reference_appearance_policy.json']['sha256'],
        source_component_files=runtime, source_component_manifest_sha256=digest(runtime),
        target_scene_render=scene_render, target_appearance_policy=candidate_policy,
        render_requirements=dict(device='CUDA', engine='CYCLES', blender_version='4.5.3',
            resolution=[512, 512], denoise=False, adaptive_sampling=False,
            scene_samples=64 if task == 'D3.1' else 256, component_samples=256,
            permitted_component_purpose='declared', allow_cpu_fallback=False),
        reference_compatibility='not_verified', target_runtime_identity=None,
        runtime_ready=False, qualification='not_evaluated',
        required_shared_work=['versioned public generator and schedule/policy digests',
            'CUDA device propagation in render_job and component worker',
            'new component implementation identity and private-reference compatibility',
            'trusted stage input/acceptance/capture handoff'])
    result['candidate_spec_sha256'] = digest(result)
    return result


def validate_cuda_component_proposal(package: D3SourcePackage, task: str, candidate: dict):
    """Static design gate only: rejects CPU reuse, pose search and sample drift."""
    expected = cuda_component_proposal(package, task)
    if candidate != expected:
        raise ContractError('CUDA component design mismatch; CPU/source qualification cannot satisfy target')
    return deepcopy(candidate)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-root', type=Path)
    parser.add_argument('--source-lock', type=Path, help='Reuse the committed allowlist without re-auditing source HEAD')
    parser.add_argument('--verify-package', type=Path, help='Verify a staged package at its current location')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--stage', type=Path)
    parser.add_argument('--reuse-verified', action='store_true')
    args = parser.parse_args()
    if args.verify_package:
        if args.source_root or args.source_lock or args.stage or args.reuse_verified:
            parser.error('--verify-package cannot be combined with source/staging options')
    elif not args.source_root:
        parser.error('--source-root is required for audit/staging; no author-cache fallback')
    if args.reuse_verified and not args.stage:
        parser.error('--reuse-verified requires --stage')
    try:
        if args.verify_package:
            report = D3SourcePackage.from_directory(args.verify_package).verify()
        else:
            inherited = Path(__file__).resolve().parents[4]
            audit = _read(args.source_lock) if args.source_lock else audit_source(args.source_root, inherited)
            stage_report = (stage_source(audit, args.source_root, args.stage, reuse_verified=args.reuse_verified)
                            if args.stage else None)
            report = stage_report if args.source_lock and args.stage else audit
        args.output.parent.mkdir(parents=True, exist_ok=True)
        # Legacy audit mode still emits the full lock. Lock-driven staging/verification emits a receipt;
        # the staged lock remains at <stage>/d3-source-lock.json.
        args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    except (ContractError, FileNotFoundError, json.JSONDecodeError) as exc:
        parser.exit(2, f'D3 source check failed: {exc}\n')
    summary = {k: report[k] for k in ('status', 'bytes', 'reused', 'runtime_ready') if k in report}
    summary['files'] = len(report['files']) if isinstance(report.get('files'), list) else report.get('files')
    print(json.dumps(summary))


if __name__ == '__main__':
    main()
