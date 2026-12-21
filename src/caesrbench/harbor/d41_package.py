"""Versioned D4.1 public package and maintainer execution binding; no launcher.

The frozen release is validated with its original contract. New policy is bound
separately, never fed back into the historical load_config or admission receipt.
Only ``public`` may be exposed to an agent; execution_contract.json is private.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import hashlib
from importlib import metadata
import json
from pathlib import Path
import shutil
import stat

from .schema import ContractError, TaskProfile, relative_path

RELEASE_SHA256 = '4e6d84caa29f7a27bf73aa8393bbee2251d6f80451ad17c784d0b135544483ad'
SOURCE_MANIFEST_SHA256 = '42d249e39660e7b9c2daf2210d8dba799af34eeaea6ffb763786ee19add046a4'
MAINTENANCE_SHA256 = '06fcf8149fc5a694f321d9e1f395e9c1748682de5f3ac15f348a94dad6bf8e25'
TASK = 'tasks/D4.1'
RUNTIME = 'assets/runtimes/shared-cpu'
VERSION = 'harbor-d41-execution-v1'


def _sha(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def _file(root, name):
    if any(p.is_symlink() for p in (root, *root.parents)):
        raise ContractError('Linked input root')
    relative_path(name)
    path = root / name
    for parent in (path, *path.parents):
        if parent == root:
            break
        if parent.is_symlink():
            raise ContractError('Linked input: ' + name)
    if not path.is_file() or not stat.S_ISREG(path.stat().st_mode):
        raise ContractError('Missing or nonregular input: ' + name)
    return path


def _checked(root, name, expected):
    path = _file(root, name)
    if _sha(path) != expected:
        raise ContractError('Source identity mismatch: ' + name)
    return path


def _inventory(root):
    if any(p.is_symlink() for p in (root, *root.parents)):
        raise ContractError('Linked inventory root')
    files = {}
    for path in sorted(root.rglob('*')):
        if path.is_symlink():
            raise ContractError('Linked inventory member: ' + str(path))
        if path.is_dir():
            continue
        name = path.relative_to(root).as_posix()
        files[name] = _sha(_file(root, name))
    return files


def _json(path):
    return json.loads(path.read_text())


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x') as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write('\n')
    path.chmod(0o600)


@dataclass(frozen=True)
class PreparedD41:
    source_root: Path
    task_root: Path
    runtime: Path
    public: Path
    contract_path: Path
    _contract_json: str
    _contract_file_sha256: str

    @property
    def contract(self):
        """Return a detached snapshot; callers cannot mutate the trusted binding."""
        return json.loads(self._contract_json)

    def verify(self):
        """Recheck source inputs/public bytes before a stage; no runtime rehash."""
        contract = self.contract
        if (self.task_root != self.source_root / TASK or self.runtime != self.source_root / RUNTIME
                or contract['source_root'] != str(self.source_root)
                or self.public != self.contract_path.parent / 'public'):
            raise ContractError('Prepared roots differ from their bound source/public locations')
        for path in (self.source_root, self.task_root, self.runtime, self.public, self.contract_path):
            if any(p.is_symlink() for p in (path, *path.parents)):
                raise ContractError('Linked prepared root')
        _checked(self.contract_path.parent, self.contract_path.name, self._contract_file_sha256)
        if _inventory(self.public) != contract['execution']['public_files']:
            raise ContractError('Versioned public inventory changed')
        verified = _validate_source(self.source_root, verify_runtime_payload=False)
        if (verified['config'] != contract['config'] or
                verified['stage_inputs'] != contract['stage_inputs']):
            raise ContractError('Execution source inputs changed')
        return True


def _stage_resources(profile):
    if not isinstance(profile, TaskProfile) or profile.task_id != 'D4.1':
        raise ContractError('D4.1 TaskProfile required')
    stages = {s.stage_id: s.data for s in profile.stages}
    result = {}
    for role, stage_id, seconds in [('development', 'development', 3600),
                                    ('simulation', 'execution', 1200),
                                    ('scoring', 'judge', 600)]:
        stage = stages[stage_id]
        r = stage['resources']
        target = dict(cpu_request=16, cpu_limit=16, memory_request_mib=32768,
                      memory_limit_mib=32768, gpu_count=1, gpu_types=['H100 80GB'],
                      workspace_mib=65536, runtime_mib=24576)
        if r != target or stage['active_seconds'] != seconds:
            raise ContractError('Unexpected D4.1 target stage: ' + stage_id)
        result[role] = dict(cpu=16, ram_gib=32, gpu=1, storage_gib=64,
                            runtime_gib=24, seconds=seconds)
    return result


def _validate_source(root, *, verify_runtime_payload=True):
    release_path = _checked(root, 'release.json', RELEASE_SHA256)
    source_manifest_path = _checked(root, 'source_manifest.json', SOURCE_MANIFEST_SHA256)
    maintenance_path = _checked(root, TASK + '/maintenance_manifest.json', MAINTENANCE_SHA256)
    release, sources, maintenance = _json(release_path), _json(source_manifest_path)['files'], _json(maintenance_path)
    rows = [r for r in release['tasks'] if r.get('task') == 'D4.1']
    if len(rows) != 1 or rows[0]['root'] != TASK or rows[0]['runtime'] != RUNTIME:
        raise ContractError('Unexpected release task/runtime boundary')
    row = rows[0]
    if not row['admission'].startswith(TASK + '/qualification/'):
        raise ContractError('Admission outside task boundary')
    admission = _json(_checked(root, row['admission'], row['admission_sha256']))['identity']
    if maintenance['task_id'] != 'D4.1' or admission['task'] != 'D4.1':
        raise ContractError('Wrong source task')
    config_path = _checked(root, TASK + '/task_config.json', maintenance['config_sha256'])
    if admission['config_sha256'] != maintenance['config_sha256']:
        raise ContractError('Admission config identity mismatch')
    # Historical strict validation remains active (including its 6000s policy).
    from caesrbench.tasks.c2_common.contract import load_config
    config = load_config(config_path)
    corpus_path = _checked(root, TASK + '/corpus.json', maintenance['corpus_sha256'])
    corpus = _json(corpus_path)
    if config['cases'] != corpus['cases'] or len(set(config['cases'])) != len(config['cases']):
        raise ContractError('Corpus/config case identity mismatch')
    for field, base in [('public_sha256', 'package/public'), ('private_sha256', 'package/private'),
                        ('stage_sha256', 'stage_code')]:
        if _inventory(root / TASK / base) != maintenance[field]:
            raise ContractError('Exact source inventory mismatch: ' + field)
    package_path = _checked(root, TASK + '/package/manifest.json', admission['package_sha256'])
    package = _json(package_path)['files']
    expected_package = {kind + '/' + n: sha for kind, field in [('public', 'public_sha256'), ('private', 'private_sha256')]
                        for n, sha in maintenance[field].items()}
    if package != expected_package or admission['candidate_code']['stage_code'] != maintenance['stage_sha256']:
        raise ContractError('Package/stage admission mismatch')
    execution_sources = maintenance.get('maintenance_sources', maintenance.get('execution_sources', {}))
    for name, sha in execution_sources.items():
        if not name.startswith(('src/', 'scripts/')) or sources.get(name) != sha:
            raise ContractError('Source manifest disagreement: ' + name)
        _checked(root, name, sha)
    for name, sha in admission['sources'].items():
        if sources.get(name) != sha:
            raise ContractError('Admission source manifest mismatch: ' + name)
        _checked(root, name, sha)
    runtime_path = _checked(root, RUNTIME + '/runtime_manifest.json', admission['runtime_sha256'])
    runtime_manifest = _json(runtime_path)
    runtime_files = runtime_manifest['files']
    runtime_root = root / RUNTIME
    observed = _inventory(runtime_root) if verify_runtime_payload else {}
    observed.pop('runtime_manifest.json', None)
    extra = observed.keys() - runtime_files.keys()
    if extra or any(observed[n] != runtime_files[n] for n in observed):
        raise ContractError('Runtime payload drift or undeclared files')
    missing_runtime = sorted(runtime_files.keys() - observed.keys())
    # Every role input is selected from a verified inventory, never a directory glob.
    stage_inputs = {role: {name: maintenance['stage_sha256'][name] for name in config[key]}
                    for role, key in [('simulation', 'simulation_files'), ('scoring', 'scoring_files')]}
    for case in config['cases']:
        for name in config['input_files']:
            if 'cases/' + case + '/' + name not in maintenance['private_sha256']:
                raise ContractError('Missing declared case input')
    return dict(config=config, corpus=corpus, maintenance=maintenance, admission=admission,
                row=row, stage_inputs=stage_inputs, missing_runtime=missing_runtime,
                runtime_file_count=len(observed), runtime_bytes=sum((runtime_root / n).stat().st_size for n in observed))


def _render_public(source, destination, resources, cases, expected):
    shutil.copytree(source, destination)
    if _inventory(destination) != expected:
        raise ContractError('Source public changed during copy')
    contract = _json(destination / 'contract.json')
    contract['schema'] = 'harbor-c2-public-contract-1'
    contract['task_version'] = VERSION
    contract['stages'] = deepcopy(resources)
    contract['lifecycle']['development_seconds'] = 3600
    contract['common_time_policy']['formal_seconds'] = 3600
    contract['common_time_policy']['elapsed_reminder_seconds'] = 1200
    contract['common_time_policy']['remaining_warning_seconds'] = 600
    contract['common_time_policy']['retries_reset_deadline'] = False
    budget = _json(destination / 'budget.json')
    for key, role, seconds_key in [('agent_dev', 'development', 'active_seconds'),
                                   ('simulation', 'simulation', 'seconds_per_case'),
                                   ('scoring', 'scoring', 'seconds_per_case')]:
        budget[key] = {k: v for k, v in resources[role].items() if k != 'seconds'}
        budget[key][seconds_key] = resources[role]['seconds']
    public_corpus = _json(destination / 'corpus.json')
    public_corpus['formal_development_seconds'] = 3600
    for name, value in [('contract.json', contract), ('budget.json', budget), ('corpus.json', public_corpus)]:
        (destination / name).write_text(json.dumps(value, indent=2, allow_nan=False) + '\n')
    replacements = {
        'TASK.md': [('100 minutes / 6000 active seconds', '60 minutes / 3600 active seconds')],
        'DEVELOPMENT.md': [('Formal development is 6000 seconds', 'Formal development is 3600 seconds')],
        'TASK_DETAILS.md': [('| Agent development | 16 | 32 | 1 | 50 | 100 min |', '| Agent development | 16 | 32 | 1 | 64 | 60 min |'),
                            ('| Simulation / case | 16 | 32 | 1 | 50 | 30 min |', '| Simulation / case | 16 | 32 | 1 | 64 | 20 min |'),
                            ('| Private scoring / case | 16 | 32 | 0 | 50 | 10 min |', '| Private scoring / case | 16 | 32 | 1 | 64 | 10 min |')],
    }
    for name, pairs in replacements.items():
        path = destination / name
        text = path.read_text()
        for old, new in pairs:
            if text.count(old) != 1:
                raise ContractError('Unexpected public policy text: ' + name)
            text = text.replace(old, new)
        if name == 'TASK_DETAILS.md':
            text += '\nRuntime storage is a separate 24 GiB allowance in each stage. Private scoring keeps the original CPU algorithm.\n'
        path.write_text(text)
    # No source/private binding or case ID may leak into the public package.
    for path in destination.rglob('*'):
        if path.is_file():
            data = path.read_bytes()
            if any(case.encode() in data for case in cases):
                raise ContractError('Private case identifier in public output')
            path.chmod(0o600)


def prepare_d41(source_root: Path, destination: Path, profile: TaskProfile) -> PreparedD41:
    """Verify frozen inputs and create an absent output; never provision a backend.

    Full restored runtime bytes are hashed but not copied or executed. Missing
    runtime members are explicit blockers; modified or extra bytes are rejected.
    A successful preparation is not runtime qualification or Pod authorization.
    """
    source_root, destination = Path(source_root).absolute(), Path(destination).absolute()
    for path in (source_root, destination):
        if any(p.is_symlink() for p in (path, *path.parents)):
            raise ContractError('Linked source or destination root')
    source_root, destination = source_root.resolve(strict=True), destination.resolve()
    if destination.is_relative_to(source_root) or source_root.is_relative_to(destination):
        raise ContractError('Source/destination overlap')
    if destination.exists():
        raise ContractError('Destination must be absent')
    resources = _stage_resources(profile)
    verified = _validate_source(source_root)
    config = verified['config']
    if len(config['cases']) != profile.data['case_count']:
        raise ContractError('Profile/source case count mismatch')
    dependency_versions = {}
    dependency_blockers = []
    for name, required in [('trimesh', '5.1.0'), ('libigl', '2.6.3')]:
        try:
            actual = metadata.version(name)
        except metadata.PackageNotFoundError:
            actual = None
        dependency_versions[name] = {'required': required, 'observed': actual}
        if actual != required:
            dependency_blockers.append('Backend scoring dependency unavailable or wrong version: ' + name + '==' + required)
    destination.mkdir(parents=True, mode=0o700)
    try:
        public = destination / 'public'
        _render_public(source_root / TASK / 'package/public', public, resources, config['cases'], verified['maintenance']['public_sha256'])
        public_files = _inventory(public)
        source = dict(release_sha256=RELEASE_SHA256, source_manifest_sha256=SOURCE_MANIFEST_SHA256,
                      maintenance_manifest_sha256=MAINTENANCE_SHA256,
                      config_sha256=verified['admission']['config_sha256'],
                      package_sha256=verified['admission']['package_sha256'],
                      runtime_manifest_sha256=verified['admission']['runtime_sha256'],
                      admission_sha256=verified['row']['admission_sha256'])
        contract = dict(schema=VERSION, task_id='D4.1', visibility='maintainer_only',
                        source_root=str(source_root), source=source,
                        execution=dict(profile_sha256=profile.sha256, target_profile=profile.data,
                                       public_files=public_files, stage_resources=resources),
                        cases=config['cases'], config=config, corpus=verified['corpus'],
                        stage_inputs=verified['stage_inputs'],
                        private_files=verified['maintenance']['private_sha256'],
                        runtime=dict(path=RUNTIME, manifest_sha256=source['runtime_manifest_sha256'],
                                     verified_file_count=verified['runtime_file_count'],
                                     verified_bytes=verified['runtime_bytes'], missing_files=verified['missing_runtime']),
                        limits=dict(submission_bytes=config['submission_bytes'], capture_bytes=config['capture_bytes']),
                        backend_dependencies=dependency_versions, runtime_ready=False, blockers=[
                            *dependency_blockers,
                            *(['Missing runtime payload files'] if verified['missing_runtime'] else []),
                            'Controller dependencies and backend setup require separate readiness validation',
                            'No prepare/execute/scoring/cleanup qualification has run',
                            *profile.blockers()])
        # Identity excludes itself, includes exact public bytes and immutable source identities.
        contract['execution_sha256'] = hashlib.sha256(json.dumps(contract, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
        contract_path = destination / 'execution_contract.json'
        _write(contract_path, contract)
        return PreparedD41(source_root, source_root / TASK, source_root / RUNTIME, public, contract_path,
                           json.dumps(contract, sort_keys=True, allow_nan=False), _sha(contract_path))
    except BaseException:
        shutil.rmtree(destination)
        raise
