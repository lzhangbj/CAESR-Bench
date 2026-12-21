"""Versioned C1 public copies and trusted deadline binding; no launch or scoring.

The selected release remains byte-identical. Its original qualification verifier
runs against that original release, never against a relabelled Harbor copy. New
public identities have their own verifier; legacy 6000-second entrypoints retain
their original behavior and cannot authorize the new 3600-second publication.
"""
from __future__ import annotations

import ast
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import datetime
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil

from .schema import ContractError, FileIdentity, TaskBinding, TaskProfile, digest, relative_path
from .lifecycle import inventory

VERSION = 'harbor-c1-public-v1'
SCOPES = {'D1.3': 'released_reference_agreement',
          'D1.5': 'synthetic_observed_surface_and_novel_view'}
LARGE_TASKS = frozenset({'D1.3', 'D1.5', 'D3.5'})


@dataclass(frozen=True)
class C1SourceIdentity:
    release_sha256: str
    selection_sha256: str
    inventory_sha256: str

    def files(self):
        return (FileIdentity('release.json', self.release_sha256),
                FileIdentity('task-selection.json', self.selection_sha256),
                FileIdentity('inventory.json', self.inventory_sha256))


SELECTED_C1_IDENTITY = C1SourceIdentity(
    '207e1421c365d678375262c8360d2162913207007af6646fea7706c9ba7f0ad9',
    'd6971452aefd21b5f249abbf3a777561550a5bd8dec02f5ace859ea7d47863b3',
    '442d67c10b66f2b7642f9b1672afb3808e7852fa0ac8f61b73dfb2173ba11e04')


def _bytes(value):
    return (json.dumps(value, indent=2, ensure_ascii=True, allow_nan=False)+'\n').encode()


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _plain(path):
    path = Path(path).absolute()
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ContractError('C1 package roots and ancestors must not be linked')
    return path


def _inventory(root):
    return inventory(root, max_bytes=None, max_entries=None)


def _target(profile):
    task = profile.task_id
    if not (task.startswith(('D1.', 'D2.', 'D3.')) and profile.data['category'] == 'C1'):
        raise ContractError('A C1 target profile is required')
    expected = 4*1024**3 if task in LARGE_TASKS else 512*1024**2
    if profile.data.get('limits', {}).get('submission_bytes') != expected:
        raise ContractError('C1 submission tier differs from 512 MiB / 4 GiB policy')
    development = [s for s in profile.stages if s.data['kind'] == 'development']
    if len(development) != 1 or development[0].data['active_seconds'] != 3600:
        raise ContractError('C1 public development must use 3600 seconds')
    return expected


def _source(release_root, profile, identity):
    root = _plain(release_root)
    if not isinstance(identity, C1SourceIdentity):
        raise ContractError('Explicit pinned C1 source identity required')
    for entry in identity.files():
        entry.verify(root)
    release = json.loads((root/'release.json').read_text())
    if (release.get('release_id') != 'c1-scoped-qualified-20261105'
            or (root/'CANDIDATE_NOT_ADMITTED.json').exists()):
        raise ContractError('Unexpected or pending C1 source release')
    selected = json.loads((root/'task-selection.json').read_text())
    rows = [r for r in selected['tasks'] if r['task'] == profile.task_id]
    if len(rows) != 1:
        raise ContractError('C1 task selection must be unique')
    row = rows[0]
    component = profile.task_id in {'D3.1', 'D3.2'}
    private = (f'components/d31-d32/references/{profile.task_id}/private' if component
               else f'cases/{profile.task_id}/private')
    grader = 'components/d31-d32/runtime' if component else 'source'
    if (row['profile'] != profile.data['profile']
            or row['public'] != f'cases/{profile.task_id}/public'
            or row['private'] != private
            or row['controller_runtime'] != 'source' or row['grader_runtime'] != grader):
        raise ContractError('Selected C1 source ABI or public/private boundary differs')
    records = json.loads((root/'inventory.json').read_text())
    for name, sha in row['public_files'].items():
        relative_path(name)
        path = row['public']+'/'+name
        record = records.get(path, {})
        if record.get('sha256') != sha:
            raise ContractError('Public selection differs from pinned release inventory')
        FileIdentity(path, sha).verify(root)
        if (root/path).stat().st_size != record.get('bytes'):
            raise ContractError('Public source byte count differs')
    if _inventory(root/row['public']) != row['public_files']:
        raise ContractError('C1 source public contains missing or undeclared files')
    if 'TASK.md' not in row['public_files']:
        raise ContractError('C1 source task instructions missing')
    return root, row, records


def verify_source_qualification(release_root, profile, *, source_identity=SELECTED_C1_IDENTITY):
    """Call the original, hash-verified scoped gate without changing its scope.

    Other tasks do not inherit these two scientific certificates. The returned
    source fact is never Harbor runtime admission or official campaign permission.
    """
    root, _, records = _source(release_root, profile, source_identity)
    task = profile.task_id
    if task not in SCOPES:
        return dict(task=task, source_scoped_qualification='not_applicable',
                    harbor_runtime_qualified=False, official_run=False)
    relative = 'tools/scientific_admission.py'
    row = records.get(relative)
    if not row:
        raise ContractError('Original C1 qualification verifier missing from pinned inventory')
    certificate = records.get('scientific-qualification.json')
    if not certificate:
        raise ContractError('Original scientific certificate missing from pinned inventory')
    FileIdentity('scientific-qualification.json', certificate['sha256']).verify(root)
    FileIdentity(relative, row['sha256']).verify(root)
    code = root/relative
    source = code.read_bytes()
    if len(source) != row['bytes'] or _sha(source) != row['sha256']:
        raise ContractError('Original qualification verifier byte count changed')
    spec = importlib.util.spec_from_file_location('_harbor_original_c1_'+row['sha256'], code)
    module = importlib.util.module_from_spec(spec)
    # Execute only the explicitly selected trusted verifier, never task artifacts.
    # Compile the already-hashed bytes directly: no stale pyc or source sys.path.
    exec(compile(source, str(code), 'exec'), module.__dict__)
    result = module.verify(root, task)
    FileIdentity('scientific-qualification.json', certificate['sha256']).verify(root)
    if (result.get('qualified_scoring') is not True or result.get('task') != task
            or result.get('scope') != SCOPES[task] or result.get('official_run') is not False
            or result.get('independent_uniform_physical_accuracy') is not False):
        raise ContractError('Original qualification changed task or scientific scope')
    return dict(source_qualification=result, verifier_sha256=row['sha256'],
                source_scoped_qualification='verified_original_release_only',
                harbor_runtime_qualified=False, official_run=False)


def _active_stages(profile):
    return [s.data for s in profile.stages if s.data['kind'] in
            ('development', 'build', 'capture', 'judge')]


def _budget(profile, original):
    result = deepcopy(original)
    size = _target(profile)
    result.update(schema=VERSION, task_id=profile.task_id, profile=profile.data['profile'],
        publication_version=VERSION, target_profile_sha256=profile.sha256,
        development_seconds=3600, submission_bytes=size, source_bytes=size,
        package_bytes=size, agent_time_policy='periodic-20m-final-10m-v1',
        reminder_interval_seconds=1200, finalization_warning_seconds=600,
        extra_five_minute_warning=False, submission_deadline_utc=None,
        setup_and_queue_excluded=True, retries_reset_deadline=False,
        official_run=False, benchmark_eligible=False, runtime_ready=False,
        session_ready=False, enforcement_qualified=False,
        qualification='new_harbor_public_copy_requires_runtime_admission')
    if isinstance(result.get('source'), dict):
        result['source']['total_bytes'] = size
    if 'capture_bytes' in profile.data.get('limits', {}):
        result['capture_bytes'] = profile.data['limits']['capture_bytes']
    # Exact stage IDs and scopes prevent D1 judge phases / D3 capture components
    # from becoming independent renewable deadlines in public declarations.
    stages = {}
    for s in _active_stages(profile):
        old = deepcopy(original.get('stages', {}).get(s['stage_id'],
                       original.get('stages', {}).get(s['kind'], {})))
        old.update(kind=s['kind'], active_seconds=s['active_seconds'],
            budget_scope=s['budget_scope'], shared_scope_limit_seconds=s.get('shared_scope_limit_seconds'),
            resources=s['resources'])
        resources = s['resources']
        execution = dict(cpu_cores=resources['cpu_limit'], memory_mib=resources['memory_limit_mib'],
            gpu_count=resources['gpu_count'], workspace_mib=resources['workspace_mib'],
            runtime_storage_mib=resources['runtime_mib'], command_wall_seconds=s['active_seconds'])
        if isinstance(old.get('execution'), dict):
            old['execution'].update(execution)
        if 'seconds' in old:
            old['seconds'] = s['active_seconds']
            old.update({k:v for k,v in execution.items() if k in old})
        stages[s['stage_id']] = old
    result['stages'] = stages
    return result


def _sdk_profiles(data, profile):
    """Version only a copied SDK; keep the original allocator in the frozen root."""
    text = data.decode()
    tree = ast.parse(text)
    if not any(isinstance(n, ast.FunctionDef) and n.name == 'stage_allocation' for n in tree.body):
        raise ContractError('Unexpected source SDK allocation shape')
    by_role = {}
    for s in _active_stages(profile):
        role = s['kind']
        if role not in ('development', 'build', 'judge'):
            continue
        row = dict(seconds=s['active_seconds'], resources=s['resources'])
        if role in by_role and by_role[role] != row:
            raise ContractError('Legacy SDK role cannot represent differing target substage resources')
        by_role[role] = row
    if set(by_role) != {'development','build','judge'}:
        raise ContractError('Incomplete D1 SDK target stages')
    text += '\n# Versioned Harbor copy; original source qualification is checked separately.\n'
    text += '_HARBOR_POLICY = '+repr(by_role)+'\n'
    text += '_HARBOR_SOURCE_STAGE_ALLOCATION = stage_allocation\n'
    text += '_HARBOR_SUBMISSION_BYTES = '+repr(_target(profile))+'\n'
    text += '''def stage_allocation(role, *, active_seconds=None):
    from dataclasses import replace
    from math import isfinite
    row = _HARBOR_POLICY[role]
    seconds = row['seconds'] if active_seconds is None else active_seconds
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not isfinite(seconds) or not 0 < seconds <= row['seconds']:
        raise ValueError('Harbor stage deadline exceeds its bound public limit')
    original = _HARBOR_SOURCE_STAGE_ALLOCATION(role, active_seconds=seconds)
    r = row['resources']
    execution = replace(original.execution, cpu_cores=r['cpu_limit'], memory_mib=r['memory_limit_mib'],
        workspace_mib=r['workspace_mib'], runtime_storage_mib=r['runtime_mib'], gpu_count=r['gpu_count'],
        command_wall_seconds=seconds, guest_file_bytes=r['workspace_mib']*1024**2)
    return replace(original, active_seconds=seconds, execution=execution,
        snapshot_bytes=_HARBOR_SUBMISSION_BYTES if role == 'development' else original.snapshot_bytes)
'''
    return text.encode()


def _embedded_spec(data, old, new):
    tree = ast.parse(data.decode())
    matches = [n for n in tree.body if isinstance(n, ast.Assign)
               and any(isinstance(t, ast.Name) and t.id == 'SPEC' for t in n.targets)]
    if len(matches) != 1 or ast.literal_eval(matches[0].value) != old:
        raise ContractError('D3 embedded validator does not match the original scene contract')
    matches[0].value = ast.parse(repr(new), mode='eval').body
    return (ast.unparse(ast.fix_missing_locations(tree))+'\n').encode()


@dataclass(frozen=True)
class PreparedC1Public:
    directory: Path
    receipt_sha256: str

    @property
    def public(self):
        return self.directory/'public'

    def receipt(self):
        FileIdentity('public_binding.json', self.receipt_sha256).verify(_plain(self.directory))
        return json.loads((self.directory/'public_binding.json').read_text())

    def public_files(self, prefix='public'):
        relative_path(prefix)
        return tuple(FileIdentity(prefix+'/'+name, sha)
                     for name, sha in sorted(self.receipt()['public_files'].items()))


D1_OFFLINE_NOTICE = (
    'The task guest is offline during development, build and judging. Use the '
    'provided generic tools, documentation and resources; downloads from the '
    'guest are unavailable. The trusted agent CLI may connect to its selected '
    'model service outside the guest. Only the supplied RGB observations are '
    'target evidence; retrieving target assets, hidden data, body fits, '
    'calibration, mirrors or leaked solutions remains prohibited.\n')

D1_IMAGE_PREVIEWS = """# Reading image previews

The original observations remain unchanged in /public/observations. Some D1.3
and D1.5 observations exceed 1 MiB. read_image automatically creates a derived
RGB PNG viewing preview inside the guest (at most 512 pixels per side and
1 MiB), reporting original dimensions. Originals remain unchanged. It accepts
still PNG, JPEG, WebP and BMP up to 32 MiB and 16 megapixels; animations and
scientific high-bit-depth images require explicit preparation.
For custom detail crops or reusable viewing copies, use exec and Pillow:

```sh
python3 - <<'PYTHON'
from pathlib import Path
from PIL import Image
output = Path('/work/previews')
output.mkdir(parents=True, exist_ok=True)
for source in sorted(Path('/public/observations').glob('*.png')):
    with Image.open(source) as original:
        preview = original.convert('RGB')
        preview.thumbnail((512, 512))
        clean = Image.new('RGB', preview.size)
        clean.paste(preview)
        target = output / source.name
        clean.save(target, format='PNG')
        assert target.stat().st_size <= 1024 * 1024
        print(target)
PYTHON
```

Call read_image on a resulting /work/previews path. These are derived viewing
copies, not replacement observations or scientific evidence. Keep original
image IDs, dimensions and camera conventions when fitting and submitting.
The full-resolution originals remain available for programmatic analysis.
You may also crop an original into small RGB PNG viewing copies for detail.
"""


def _d1_offline_text(text):
    # Known authoring-era wording is replaced only in newly generated copies.
    text = text.replace('Controlled internet permits generic tools and models.',
                        'Use the provided generic tools and models offline.')
    return text.replace('Generic documentation, packages and models may be accessed through '
                        'controlled internet;',
                        'Provided generic documentation, packages and models may be used offline;')


D2_OFFLINE_NOTICE = (
    'The task guest is offline during development and judging. Use the provided '
    'tools, dependencies, documentation and generic models; downloads from the guest '
    'are unavailable. The trusted agent CLI may connect to its selected model service '
    'outside the guest. Use only public observations as target evidence. Source '
    'episodes, private fitted assets/motion and held-out labels are prohibited, '
    'including mirrors/services. Judging executes only trusted numeric-scene code.\n')


def _d2_offline_text(text):
    legacy = '''Development networking uses the provided HTTP(S) proxy; shared model/storage
hosts require the checked helper:

```sh
PYTHONPATH=/public/interface:/opt/vendor python3 -m caesrbench.runtime.source_fetch URL --output PATH
```

General tools, documentation and models may be acquired within the budget and
network policy. Judging is offline and executes only trusted numeric-scene code.'''
    return text.replace(legacy, '').rstrip() + '\n\n' + D2_OFFLINE_NOTICE


def validate_d3_schedule(public, contract, *, required=True, component=None):
    """Validate disclosed science inputs before allocation; never repair bad inputs."""
    from caesrbench.tasks.d3_construction.evaluation_schedule import validate_schedule
    public = Path(public)
    path = public / 'evaluation_schedule.json'
    if not path.exists() and not required:
        return None
    schedule = json.loads(path.read_text())
    if component is not None:
        from .d31_schedule import validate
        validate(schedule, contract, component)
    else:
        validate_schedule(schedule, contract)
    if contract['task_id'] == 'D3.2':
        policy = json.loads((public / 'task_policy.json').read_text())
        if policy.get('evaluation_schedule') != schedule:
            raise ContractError('D3.2 policy schedule differs from public schedule')
    return schedule


def _d3_rebind_schedule(public, old, new, update, *, component=None):
    """Rebind only a package ceiling change, retaining all scientific sampling."""
    from caesrbench.tasks.d3_construction.evaluation_schedule import digest, validate_schedule
    expected = deepcopy(old)
    expected['limits']['package_bytes'] = new['limits']['package_bytes']
    if new != expected:
        raise ContractError('D3 schedule conversion permits only package_bytes')
    # Unscheduled legacy sources retain their ABI; executable adapters require
    # schedules for D3.1--4. Never turn a malformed existing schedule into a pass.
    schedule = validate_d3_schedule(public, old, required=False, component=component)
    if schedule is None:
        return
    rebound = deepcopy(schedule)
    rebound['contract_sha256'] = digest(new)
    if component is not None:
        from .d31_schedule import validate
        validate(rebound, new, component)
    else:
        validate_schedule(rebound, new)
    update('evaluation_schedule.json', _bytes(rebound))
    if old['task_id'] == 'D3.2':
        policy = json.loads((Path(public) / 'task_policy.json').read_text())
        policy['evaluation_schedule'] = rebound
        update('task_policy.json', _bytes(policy))


def prepare_public(release_root, destination, profile: TaskProfile, *,
                   source_identity=SELECTED_C1_IDENTITY) -> PreparedC1Public:
    """Generate an absent versioned installation containing public/ and a private receipt."""
    _target(profile)
    root, source, records = _source(release_root, profile, source_identity)
    destination = _plain(destination)
    if destination.exists() or destination.is_relative_to(root) or root.is_relative_to(destination):
        raise ContractError('C1 output must be absent and disjoint from the frozen release')
    qualification = verify_source_qualification(root, profile, source_identity=source_identity)
    destination.mkdir(parents=True, mode=0o700)
    public = destination/'public'
    public.mkdir(mode=0o700)
    changes = {}
    component = None
    if profile.task_id == 'D3.1' and (root/'components/d31-d32/runtime/src/caesrbench/tasks/d3_construction/evaluation_schedule.py').is_file():
        from .d31_schedule import bundle
        component = bundle(root)
    try:
        for name, sha in source['public_files'].items():
            src = root/source['public']/name
            FileIdentity(source['public']+'/'+name, sha).verify(root)
            target = public/name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, target)
            FileIdentity(name, sha).verify(public)
        def update(name, data):
            path = public/name
            before = (changes[name]['source_sha256'] if name in changes else
                      _sha(path.read_bytes()) if path.exists() else None)
            path.write_bytes(data)
            changes[name] = dict(source_sha256=before, target_sha256=_sha(data))
        original = json.loads((public/'budget.json').read_text()) if (public/'budget.json').exists() else {}
        update('budget.json', _bytes(_budget(profile, original)))
        if profile.task_id.startswith('D2.'):
            for name in ('interface/README.md', 'interface/STATUS.md', 'TASK.md'):
                path = public/name
                if path.exists():
                    update(name, _d2_offline_text(path.read_text()).encode())
        if profile.task_id.startswith('D1.'):
            for path in sorted(public.rglob('*.md')):
                original_text = path.read_text()
                offline_text = _d1_offline_text(original_text)
                if offline_text != original_text:
                    update(str(path.relative_to(public)), offline_text.encode())
            readme = public/'interface/README.md'
            if readme.exists():
                update('interface/README.md', (readme.read_text() + '\n' + D1_OFFLINE_NOTICE).encode())
            if profile.task_id in {'D1.3', 'D1.5'}:
                update('interface/IMAGE_PREVIEWS.md', D1_IMAGE_PREVIEWS.encode())
            humans = public/'interface/HUMANS.md'
            if profile.task_id == 'D1.4' and humans.exists():
                update('interface/HUMANS.md', (humans.read_text() +
                    '\nThe generic model manifest and licenses are available read-only in '
                    '/stage/model-licenses, including the implementation license in '
                    'reference/smplx-0.1.28-LICENSE.\n').encode())
        prompt = (public/'TASK.md').read_text()
        if profile.task_id.startswith('D1.'):
            prompt += '\n' + D1_OFFLINE_NOTICE
            if profile.task_id in {'D1.3', 'D1.5'}:
                prompt += 'read_image provides automatic viewing previews; see interface/IMAGE_PREVIEWS.md for limits and detail crops.\n'
        prompt = prompt.replace('6000 active seconds', '3600 active seconds').replace(
            '6000 active development seconds', '3600 active development seconds')
        if profile.task_id == 'D3.1':
            prompt = prompt.replace('Native ceilings remain 128 MiB,', 'Native ceilings remain 512 MiB,')
        prompt += ('\nThis version uses 3600 seconds of active development. Read budget.json for the bound stage limits. '
                   'The trusted controller announces the fixed deadline at readiness; notices occur at elapsed '
                   '20, 40 and 50 minutes. Retrying and querying time never extend the deadline. '
                   f'The submission limit is {4 if profile.task_id in LARGE_TASKS else 512} '
                   f'{"GiB" if profile.task_id in LARGE_TASKS else "MiB"}. '
                   'Only explicit accepted submission freezes an artifact.\n')
        update('TASK.md', prompt.encode())
        sdk = 'interface/caesrbench/runtime/d1_1_profiles.py'
        if profile.task_id.startswith('D1.') and (public/sdk).exists():
            update(sdk, _sdk_profiles((public/sdk).read_bytes(), profile))
        if profile.task_id.startswith('D3.'):
            old = json.loads((public/'scene_contract.json').read_text())
            if old.get('task_id') != profile.task_id or old.get('profile') != profile.data['profile']:
                raise ContractError('D3 source contract differs from selected profile')
            new = deepcopy(old)
            new['limits']['package_bytes'] = _target(profile)
            if profile.task_id != 'D3.5':
                _d3_rebind_schedule(public, old, new, update, component=component)
            update('scene_contract.json', _bytes(new))
            validator = public/'interface/blender_submission.py'
            if validator.exists():
                update('interface/blender_submission.py', _embedded_spec(validator.read_bytes(), old, new))
            elif profile.task_id in {'D3.1', 'D3.2'}:
                # These two frozen source cases predate the session additions.
                # Install the selected original inspector, never a live-tree copy.
                for name in ('__init__.py', 'd3_construction_submission.py'):
                    source_path = 'source/src/caesrbench/runtime/'+name
                    record = records.get(source_path)
                    if not record:
                        raise ContractError('Selected D3 session inspector dependency missing')
                    FileIdentity(source_path, record['sha256']).verify(root)
                    content = (root/source_path).read_bytes()
                    if _sha(content) != record['sha256'] or len(content) != record['bytes']:
                        raise ContractError('Selected D3 inspector changed during copy')
                    target = 'interface/caesrbench/runtime/'+name
                    (public/target).parent.mkdir(parents=True, exist_ok=True)
                    if (public/target).exists() and (public/target).read_bytes() != content:
                        raise ContractError('D3 public inspector addition collides with existing source')
                    update(target, content)
                    changes[target]['selected_source_path'] = source_path
                    changes[target]['selected_source_sha256'] = record['sha256']
                update('interface/blender_submission.py', (
                    'from caesrbench.runtime.d3_construction_submission import inspect_package as _inspect\n'
                    'SPEC = '+repr(new)+'\ndef inspect_package(root):\n    return _inspect(root, SPEC)\n').encode())
            else:
                raise ContractError('D3 selected public validator missing')
        if (public/'public_manifest.json').exists():
            current = _inventory(public)
            current.pop('public_manifest.json')
            update('public_manifest.json', _bytes(current))
        files = _inventory(public)
        _source(root, profile, source_identity)  # Source changes during copy fail.
        receipt = dict(schema_version=VERSION, task_id=profile.task_id,
            profile_sha256=profile.sha256, source_release_id='c1-scoped-qualified-20261105',
            source_identity={f.path:f.sha256 for f in source_identity.files()},
            source_public_files=source['public_files'], public_files=files,
            prepared_public_sha256=digest(files), changes=changes,
            original_scoring_qualification=qualification, original_source_budget=original,
            original_qualification_applies_to='original_frozen_release_only',
            harbor_runtime_qualified=False, official_run=False,
            generator_sha256=_sha(Path(__file__).read_bytes()))
        if component is not None:
            receipt['d31_component_validator'] = component
        raw = _bytes(receipt)
        (destination/'public_binding.json').write_bytes(raw)
        (destination/'public_binding.json').chmod(0o600)
        package = PreparedC1Public(destination, _sha(raw))
        verify_public(package, profile)
        return package
    except BaseException:
        shutil.rmtree(destination)
        raise


def _deadline(value):
    if not isinstance(value, str) or not value:
        raise ContractError('Trusted fixed deadline must be a timezone-aware ISO timestamp')
    try:
        if datetime.fromisoformat(value).utcoffset() is None:
            raise ValueError('Timezone missing')
    except ValueError as error:
        raise ContractError('Invalid trusted fixed deadline') from error
    return value


def _normalize_public_manifest(public, actual, normalized):
    """Preserve manifest byte identity independently of directory enumeration.

    JSON object ordering is part of the existing receipt's byte hash. Parse the
    manifest in its stored order, check its complete semantic inventory, then
    normalize deadline-dependent values in that same order. Do not sort or
    rewrite historical canonical packages just because they have been copied.
    """
    if 'public_manifest.json' not in actual:
        return normalized
    path = Path(public)/'public_manifest.json'
    raw = path.read_bytes()
    manifest = json.loads(raw)
    expected = {name:sha for name,sha in actual.items() if name != 'public_manifest.json'}
    if not isinstance(manifest, dict) or raw != _bytes(manifest) or manifest != expected:
        raise ContractError('Public manifest differs from the current public files or canonical JSON')
    result = dict(normalized)
    prepared = {name:normalized[name] for name in manifest}
    result['public_manifest.json'] = _sha(_bytes(prepared))
    return result


def _refresh_public_manifest(public, actual):
    """Update a verified session manifest without changing its original key order."""
    if 'public_manifest.json' not in actual:
        return
    path = Path(public)/'public_manifest.json'
    raw = path.read_bytes()
    manifest = json.loads(raw)
    expected = {name:sha for name,sha in actual.items() if name != 'public_manifest.json'}
    if not isinstance(manifest, dict) or raw != _bytes(manifest) or manifest.keys() != expected.keys():
        raise ContractError('Public manifest membership or serialization changed during deadline publication')
    path.write_bytes(_bytes({name:expected[name] for name in manifest}))


def verify_public(package: PreparedC1Public, profile: TaskProfile, *, trusted_deadline_utc=None):
    """Verify all new bytes; the only runtime mutation is an externally trusted deadline."""
    receipt = package.receipt()
    if receipt.get('schema_version') == 'harbor-c1-separated-public-preparation-v1':
        raise ContractError('Separated public preparation is not runnable: checker/worker ABI and trusted science runtime are pending')
    if (receipt['schema_version'] not in (VERSION, D34_SEPARATE_VERSION, D32_SEPARATE_VERSION) or receipt['task_id'] != profile.task_id
            or receipt['profile_sha256'] != profile.sha256):
        raise ContractError('C1 public/profile identity mismatch')
    actual = _inventory(_plain(package.public))
    budget_path = package.public/'budget.json'
    budget = json.loads(budget_path.read_text())
    if budget_path.read_bytes() != _bytes(budget):
        raise ContractError('C1 public budget must use the trusted canonical serialization')
    if trusted_deadline_utc is not None:
        _deadline(trusted_deadline_utc)
    if budget.get('submission_deadline_utc') != trusted_deadline_utc:
        raise ContractError('C1 published deadline differs from trusted controller deadline')
    normalized = dict(actual)
    budget['submission_deadline_utc'] = None
    normalized['budget.json'] = _sha(_bytes(budget))
    normalized = _normalize_public_manifest(package.public, actual, normalized)
    if normalized != receipt['public_files'] or digest(normalized) != receipt['prepared_public_sha256']:
        raise ContractError('C1 public bytes changed outside the fixed deadline field')
    if receipt['schema_version'] == D34_SEPARATE_VERSION:
        _verify_d34_policy(package, profile, receipt)
    if receipt['schema_version'] == D32_SEPARATE_VERSION:
        from .d32_public import verify
        verify(package,profile,receipt)
    if (budget['development_seconds'] != 3600 or budget['submission_bytes'] != _target(profile)
            or budget['target_profile_sha256'] != profile.sha256):
        raise ContractError('C1 public time/submission policy differs from target')
    if profile.task_id in {'D3.1', 'D3.2', 'D3.3', 'D3.4'} and receipt['schema_version'] != D32_SEPARATE_VERSION:
        validate_d3_schedule(package.public,
            json.loads((package.public / 'scene_contract.json').read_text()), required=False,
            component=receipt.get('d31_component_validator'))
    return dict(passed=True, actual_public_sha256=digest(actual),
        prepared_public_sha256=receipt['prepared_public_sha256'], deadline_utc=trusted_deadline_utc,
        permitted_change='trusted_fixed_deadline_only' if trusted_deadline_utc else 'none',
        harbor_runtime_qualified=False, official_run=False)


def publish_deadline(package, profile, deadline_utc):
    """Publish once to a disposable session copy using the existing controller clock.

    Keep the canonical installation unchanged for raw TaskBinding verification.
    A session copy is verified by verify_public with that same trusted deadline;
    its canonical receipt stays byte-identical. This never creates a clock.
    """
    _deadline(deadline_utc)
    verify_public(package, profile)
    path = package.public/'budget.json'
    value = json.loads(path.read_text())
    value['submission_deadline_utc'] = deadline_utc
    path.write_bytes(_bytes(value))
    _refresh_public_manifest(package.public, _inventory(package.public))
    return verify_public(package, profile, trusted_deadline_utc=deadline_utc)


def replace_public_binding(binding: TaskBinding, profile: TaskProfile, package: PreparedC1Public, *,
                           source_public_prefix: str, target_public_prefix='public') -> TaskBinding:
    """Identity-only transformation; caller installs public/ at target_public_prefix.

    Private/runtime identities, cases and entrypoints retain their original roles.
    New generated files are visible to development and stages already consuming
    the original task instructions/budget. The private publication receipt is not
    part of the agent-visible package and must be retained by the controller.
    """
    binding.validate_identity(profile)
    verify_public(package, profile)
    receipt = package.receipt()
    source_public_prefix = relative_path(source_public_prefix).rstrip('/')+'/'
    target_public_prefix = relative_path(target_public_prefix).rstrip('/')+'/'
    original = {f.path.removeprefix(source_public_prefix):f.sha256 for f in binding.public_files
                if f.path.startswith(source_public_prefix)}
    if len(original) != len(binding.public_files) or original != receipt['source_public_files']:
        raise ContractError('Binding public inputs are not the selected original C1 package')
    mapping = {source_public_prefix+n:target_public_prefix+n for n in original}
    added = set(receipt['public_files']) - set(original)
    development = {s.stage_id for s in profile.stages if s.data['kind']=='development'}
    stages = {}
    for stage, paths in binding.stage_inputs.items():
        selected = [mapping.get(p,p) for p in paths]
        if stage in development or any(p in paths for p in
                (source_public_prefix+'TASK.md', source_public_prefix+'budget.json')):
            selected.extend(target_public_prefix+n for n in sorted(added))
        stages[stage] = tuple(dict.fromkeys(selected))
    result = replace(binding, public_files=package.public_files(target_public_prefix.rstrip('/')),
        stage_inputs=stages, entrypoints={k:mapping.get(v,v) for k,v in binding.entrypoints.items()})
    result.validate_identity(profile)
    return result


SEPARATE_STRATEGY = 'separate-submission-policy-v1'
SEPARATE_SCHEMA = 'harbor-c1-separated-public-preparation-v1'
D34_SEPARATE_VERSION = 'harbor-d34-separated-public-v1'
D32_SEPARATE_VERSION = 'harbor-d32-separated-public-v1'

def prepare_d32_separate_public(release_root,destination,profile,*,source_identity=SELECTED_C1_IDENTITY):
    from .d32_public import prepare
    return prepare(release_root,destination,profile,source_identity=source_identity)



def _verify_d34_policy(package, profile, receipt):
    from .d3_submission_policy import TrustedSource, validate_submission_policy
    if profile.task_id != 'D3.4':
        raise ContractError('Separated runnable public supports native D3.4 only')
    trusted = TrustedSource(**receipt['trusted_source'])
    if trusted.source_release_sha256 != receipt['source_identity']['release.json']:
        raise ContractError('Separated source release binding differs')
    original = receipt['source_public_files']
    if trusted.source_public_inventory_sha256 != digest({'cases/D3.4/public/'+n:h for n,h in original.items()}):
        raise ContractError('Separated original public inventory binding differs')
    if (trusted.science_contract_file_sha256 != original['scene_contract.json']
            or trusted.evaluation_schedule_file_sha256 != original['evaluation_schedule.json']):
        raise ContractError('Separated original scientific source binding differs')
    public = package.public
    validate_submission_policy((public/'submission_policy.json').read_bytes(), trusted=trusted,
        profile=profile, contract_bytes=(public/'scene_contract.json').read_bytes(),
        schedule_bytes=(public/'evaluation_schedule.json').read_bytes())
    return trusted


def prepare_d34_separate_public(release_root, destination, profile, *,
                                source_identity=SELECTED_C1_IDENTITY):
    """New native-only public version from a pinned original release, not a candidate.

    Scientific bytes stay original. The installed checker owns the independent
    submission policy; the private receipt is subsequently bound by TaskBinding.
    """
    from dataclasses import asdict
    from .d3_submission_policy import TrustedSource, prepare_policy_document
    from caesrbench.runtime.d3_construction_submission import supervisor_validator_sources
    if profile.task_id != 'D3.4':
        raise ContractError('D3.4 explicit separated public required')
    root, row, records = _source(release_root, profile, source_identity)
    source = root/row['public']
    reference_prefix = row['private']+'/reference_capture/'
    reference = {n:r['sha256'] for n,r in records.items() if n.startswith(reference_prefix)}
    if reference_prefix+'capture.json' not in reference:
        raise ContractError('Pinned original reference inventory required')
    trusted = TrustedSource('D3.4', profile.sha256, source_identity.release_sha256,
        digest({row['public']+'/'+n:h for n,h in row['public_files'].items()}),
        row['public_files']['scene_contract.json'], row['public_files']['evaluation_schedule.json'],
        reference_inventory_sha256=digest(reference),
        reference_capture_file_sha256=reference[reference_prefix+'capture.json'])
    contract = (source/'scene_contract.json').read_bytes()
    schedule = (source/'evaluation_schedule.json').read_bytes()
    policy = prepare_policy_document(trusted=trusted, profile=profile,
        contract_bytes=contract, schedule_bytes=schedule)
    destination = _plain(destination)
    if destination.exists():
        raise ContractError('Separated public destination must be absent')
    destination.mkdir(parents=True)
    try:
        public = destination/'public'; shutil.copytree(source, public)
        (public/'budget.json').write_bytes(_bytes(_budget(profile, {})))
        (public/'submission_policy.json').write_bytes(_bytes(policy))
        # The original pure inspector closure plus the separate policy validator.
        checker_sources = supervisor_validator_sources()
        base = Path(__file__).parents[1]
        for name in ('harbor/__init__.py','harbor/schema.py','harbor/d3_submission_policy.py'):
            checker_sources['src/caesrbench/'+name] = (base/name).read_text()
        for name, text in checker_sources.items():
            path=public/'interface'/name.removeprefix('src/')
            path.parent.mkdir(parents=True,exist_ok=True); path.write_text(text)
        checker = ('from pathlib import Path\n'
            'from caesrbench.harbor.d3_submission_policy import TrustedSource\n'
            'from caesrbench.harbor.schema import TaskProfile\n'
            'from caesrbench.runtime.d3_construction_submission import inspect_package_separate\n'
            'TRUSTED = TrustedSource(**'+repr(asdict(trusted))+')\n'
            'PROFILE = TaskProfile.from_dict('+repr(profile.data)+')\n'
            'PUBLIC = Path(__file__).resolve().parents[1]\n'
            'def inspect_package(root):\n'
            '    return inspect_package_separate(root, trusted=TRUSTED, profile=PROFILE,\n'
            '        policy_bytes=(PUBLIC/"submission_policy.json").read_bytes(),\n'
            '        contract_bytes=(PUBLIC/"scene_contract.json").read_bytes(),\n'
            '        schedule_bytes=(PUBLIC/"evaluation_schedule.json").read_bytes())\n')
        (public/'interface/blender_submission.py').write_text(checker)
        if (public/'TASK.md').exists():
            text=(public/'TASK.md').read_text().replace('6000 active seconds','3600 active seconds')
            (public/'TASK.md').write_text(text+'\nSubmission total:512MiB; original scientific limits are unchanged. Active development:3600 seconds; budget.json contains the fixed session deadline.\n')
        if (public/'public_manifest.json').exists():
            entries=_inventory(public); entries.pop('public_manifest.json')
            (public/'public_manifest.json').write_bytes(_bytes(entries))
        files=_inventory(public)
        receipt=dict(schema_version=D34_SEPARATE_VERSION,task_id='D3.4',profile_sha256=profile.sha256,
            source_identity={f.path:f.sha256 for f in source_identity.files()},
            source_public_files=row['public_files'],public_files=files,prepared_public_sha256=digest(files),
            trusted_source=asdict(trusted),strategy=SEPARATE_STRATEGY,
            harbor_runtime_qualified=False,official_run=False)
        raw=_bytes(receipt); (destination/'public_binding.json').write_bytes(raw)
        package=PreparedC1Public(destination,_sha(raw));verify_public(package,profile)
        return package
    except BaseException:
        shutil.rmtree(destination)
        raise


def _separate_contents(profile, trusted, contract_bytes, schedule_bytes, task_policy_bytes):
    from dataclasses import asdict
    from . import d3_submission_policy
    prepare_policy_document = d3_submission_policy.prepare_policy_document
    _target(profile)
    policy = prepare_policy_document(trusted=trusted, profile=profile,
        contract_bytes=contract_bytes, schedule_bytes=schedule_bytes,
        task_policy_bytes=task_policy_bytes)
    files = {'scene_contract.json': contract_bytes, 'evaluation_schedule.json': schedule_bytes,
             'submission_policy.json': _bytes(policy), 'budget.json': _bytes(_budget(profile, {}))}
    if task_policy_bytes is not None:
        files['task_policy.json'] = task_policy_bytes
    receipt = dict(schema_version=SEPARATE_SCHEMA, strategy=SEPARATE_STRATEGY,
        task_id=profile.task_id, profile_sha256=profile.sha256, trusted_source=asdict(trusted),
        public_files={name: _sha(value) for name, value in files.items()},
        verification_scope='external-source-byte-bindings-only',
        science_semantics_verified=False, checker_worker_connected=False,
        runtime_ready=False, session_ready=False, harbor_runtime_qualified=False, official_run=False,
        required_next_boundary='trusted-science-runtime-and-separate-cap-checker-worker-ABI',
        policy_preparation_sha256=_sha(Path(d3_submission_policy.__file__).read_bytes()),
        generator_sha256=_sha(Path(__file__).read_bytes()))
    return files, receipt


def prepare_separate_public(destination, profile, *, strategy, trusted, contract_bytes,
                            schedule_bytes, task_policy_bytes=None):
    """Prepare reviewable D3.2/.4 metadata, never an executable public package.

    Explicit external source pins are mandatory. Original scientific JSON bytes
    are preserved, with no component imports, inferred source or sys.path edits.
    This preparation is deliberately rejected by verify_public/admission until
    the separate checker/worker ABI and selected scientific runtime are wired.
    """
    if strategy != SEPARATE_STRATEGY:
        raise ContractError('Explicit supported separated public strategy required')
    files, receipt = _separate_contents(profile, trusted, contract_bytes, schedule_bytes, task_policy_bytes)
    destination = _plain(destination)
    if destination.exists():
        raise ContractError('Separated preparation destination must be absent')
    destination.mkdir(parents=True, mode=0o700)
    try:
        public = destination / 'public'
        public.mkdir(mode=0o700)
        for name, content in files.items():
            (public / name).write_bytes(content)
        raw = _bytes(receipt)
        (destination / 'public_binding.json').write_bytes(raw)
        (destination / 'public_binding.json').chmod(0o600)
        result = PreparedC1Public(destination, _sha(raw))
        verify_separate_public(result, profile, trusted=trusted, contract_bytes=contract_bytes,
            schedule_bytes=schedule_bytes, task_policy_bytes=task_policy_bytes)
        return result
    except BaseException:
        shutil.rmtree(destination)
        raise


def verify_separate_public(package, profile, *, trusted, contract_bytes,
                           schedule_bytes, task_policy_bytes=None):
    """Recheck with external source anchors; result grants no runtime admission."""
    files, receipt = _separate_contents(profile, trusted, contract_bytes, schedule_bytes, task_policy_bytes)
    if package.receipt() != receipt or _inventory(_plain(package.public)) != receipt['public_files']:
        raise ContractError('Separated preparation differs from trusted source-bound declaration')
    return dict(passed=True, scope=receipt['verification_scope'], science_semantics_verified=False,
                runtime_ready=False, checker_worker_connected=False, harbor_runtime_qualified=False)
