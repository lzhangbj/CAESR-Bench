"""Explicit trusted native D3.4 cap context and detached capture sidecar.

Context path/SHA are trusted launch arguments, never read from candidate/job
fields. This does not authorize a task or make the public/adapter ABI runnable.
Component capture is deliberately unsupported in this version.
"""
import hashlib
import importlib
import importlib.util
import json
from pathlib import Path
import sys

from .d3_submission_policy import TrustedSource, _json, _exact, _hash
from .schema import TaskProfile, ContractError

MODE = 'harbor-d3-separate-capture-v1'
CONTEXT = 'harbor-d3-separate-capture-context-v1'
CONTEXT_V2 = 'harbor-d3-separate-capture-context-v2'
SIDECAR_V2 = 'harbor-d3-separate-capture-sidecar-v2'
SIDECAR = 'harbor-d3-separate-capture-sidecar-v1'
REQUIRED_MODULES = (
    'caesrbench.harbor.d3_capture_job', 'caesrbench.harbor.d3_submission_policy',
    'caesrbench.harbor.schema', 'caesrbench.harbor.tasks.d3_capture',
    'caesrbench.domains.construction_artifact',
    'caesrbench.domains.construction_worker', 'caesrbench.tasks.d3_construction.contract',
    'caesrbench.tasks.d3_construction.evaluation_schedule')


def sha(raw): return hashlib.sha256(raw).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def plain(value):
    if type(value) is not str or not Path(value).is_absolute():
        raise ContractError('Explicit absolute capture path required')
    p = Path(value)
    if '..' in p.parts or any(x.is_symlink() for x in (p, *p.parents)):
        raise ContractError('Linked/traversing capture path')
    return p


def read(record):
    if type(record) is not dict or set(record) != {'path', 'sha256'}:
        raise ContractError('Pinned input record required')
    _hash(record['sha256'])
    p = plain(record['path'])
    if not p.is_file() or p.stat().st_size > 4*1024**2:
        raise ContractError('Pinned metadata/source byte bound')
    raw = p.read_bytes()
    if len(raw) > 4*1024**2 or sha(raw) != record['sha256']:
        raise ContractError('Pinned capture input changed')
    return raw


def _relevant(name):
    return (name in REQUIRED_MODULES or name.startswith(('caesrbench.tasks.', 'caesrbench.domains.'))
            or name == 'caesrbench.harbor.tasks.d3_capture')


def verify_runtime(records):
    if type(records) is not dict or not set(REQUIRED_MODULES) <= set(records) or len(records) > 128:
        raise ContractError('Complete bounded capture runtime pins required')
    total = 0
    for name, record in records.items():
        if not _relevant(name): raise ContractError('Unexpected runtime module pin')
        total += len(read(record))
        if total > 16*1024**2: raise ContractError('Capture runtime source closure byte bound')
    for name in REQUIRED_MODULES:
        spec = importlib.util.find_spec(name)
        if spec is None or spec.origin != records[name]['path']:
            raise ContractError('Capture runtime import origin differs before import: '+name)
        importlib.import_module(name)
    for name, module in tuple(sys.modules.items()):
        if not _relevant(name) or getattr(module, '__file__', None) is None: continue
        record = records.get(name)
        if (record is None or str(plain(module.__file__)) != record['path']
                or getattr(module.__spec__, 'origin', None) != module.__file__):
            raise ContractError('Unbound or mixed capture runtime origin: '+name)
        read(record)


def load_context(path, expected_sha, *, sidecar_must_be_absent=True):
    raw = read(dict(path=path, sha256=expected_sha)); value = _json(raw)
    fields = {'schema','task_id','binding_sha256','submission','output','sidecar',
              'job_sha256','inputs','runtime_files'}
    if value.get('schema') == CONTEXT_V2:
        fields.add('native_receipt_mode')
        if value.get('native_receipt_mode') != 'derive-from-authenticated-accepted-files':
            raise ContractError('Explicit v2 native receipt derivation required')
    if set(value) != fields or value['schema'] not in (CONTEXT, CONTEXT_V2) or value['task_id'] != 'D3.4':
        raise ContractError('Separate native capture supports D3.4 only; component capture is not wired')
    for field in ('binding_sha256','job_sha256'): _hash(value[field])
    inputs = value['inputs']
    input_fields = {'trusted_source','profile','policy','contract','schedule','accepted'}
    if value['schema'] == CONTEXT: input_fields.add('native_receipt')
    if type(inputs) is not dict or set(inputs) != input_fields:
        raise ContractError('Complete trusted capture input bindings required')
    data = {k:read(v) for k,v in inputs.items()}
    output, sidecar, submission = (plain(value[k]) for k in ('output','sidecar','submission'))
    if sidecar != output.parent/(output.name+'.submission-binding.json'):
        raise ContractError('Sidecar must be the detached named capture sibling')
    if output == submission or output.is_relative_to(submission) or submission.is_relative_to(output):
        raise ContractError('Submission and output overlap')
    if sidecar_must_be_absent and sidecar.exists(): raise ContractError('Capture sidecar already exists')
    trusted = TrustedSource(**_json(data['trusted_source']))
    profile = TaskProfile.from_dict(_json(data['profile']))
    if trusted.task_id != 'D3.4' or profile.task_id != 'D3.4':
        raise ContractError('Native context task mismatch')
    verify_runtime(value['runtime_files'])
    return value, data, trusted, profile


def inspect_capture_package(root, job, output, *, context_path, context_sha256):
    """Revalidate all external pins and bytes at each repeated inspection point."""
    if job.get('submission_mode') != MODE or job.get('reference_appearance_capture') or job.get('reference_geometry_only'):
        raise ContractError('Explicit native D3.4 job required; components are not wired')
    context, data, trusted, profile = load_context(context_path, context_sha256)
    if str(plain(str(root))) != context['submission'] or str(plain(str(output))) != context['output']:
        raise ContractError('Capture execution paths differ from trusted context')
    bound_job = {k:v for k,v in job.items() if k != 'accepted_receipt'} if context['schema'] == CONTEXT_V2 else job
    if sha(canonical(bound_job)) != context['job_sha256']:
        raise ContractError('Capture job differs from trusted context')
    spec, schedule = _json(data['contract']), _json(data['schedule'])
    _exact(job['contract'], spec); _exact(job['evaluation_schedule'], schedule)
    _exact(job['queries'], schedule['queries']); _exact(job['cameras'], spec['cameras'])
    if job.get('render') is not True: raise ContractError('Original render=true required')
    accepted = _json(data['accepted'])
    expected_native = _json(data['native_receipt']) if context['schema'] == CONTEXT else None
    if (accepted.get('task_id') != 'D3.4' or accepted.get('profile_sha256') != profile.sha256
            or accepted.get('binding_sha256') != context['binding_sha256']):
        raise ContractError('Trusted acceptance task/profile/binding mismatch')
    if expected_native is not None: _exact(job['accepted_receipt'], expected_native)
    if context['schema'] == CONTEXT_V2:
        if any((Path(root)/name).lstat().st_mode & 0o222 for name in ('scene.blend','mapping.json','summary.md')):
            raise ContractError('V2 accepted files must be read-only')
    from caesrbench.domains.construction_artifact import inspect_package_separate
    native, mapping, binding = inspect_package_separate(root, trusted=trusted, profile=profile,
        policy_bytes=data['policy'], contract_bytes=data['contract'], schedule_bytes=data['schedule'])
    if expected_native is not None: _exact(native, expected_native)
    if 'accepted_receipt' in job: _exact(job['accepted_receipt'], native)
    rows = accepted.get('files')
    if (type(rows) is not list or len(rows) != 3 or any(type(r) is not dict for r in rows)
            or len({r.get('path') for r in rows}) != 3
            or {r.get('path'):r.get('sha256') for r in rows} != {k:v['sha256'] for k,v in native['files'].items()}):
        raise ContractError('Native capture differs from accepted file identity')
    verify_runtime(context['runtime_files'])  # Include modules imported by original semantics.
    return native, mapping, binding


def write_capture_sidecar(root, job, output, native, *, context_path, context_sha256):
    """Reinspect and bind small capture metadata, outside original file inventory."""
    actual, _, binding = inspect_capture_package(root, job, output,
        context_path=context_path, context_sha256=context_sha256)
    _exact(native, actual)
    context, data, _, _ = load_context(context_path, context_sha256)
    capture_path = plain(str(Path(output)/'capture.json'))
    if not capture_path.is_file() or capture_path.stat().st_size > 4*1024**2:
        raise ContractError('Capture metadata missing/oversized')
    raw = capture_path.read_bytes(); capture = _json(raw)
    required = dict(version='d3-native-samples-v2',task_id='D3.4',package=native,
        contract_sha256=binding['science_contract_sha256'],
        evaluation_schedule_sha256=binding['evaluation_schedule_sha256'],
        render_policy=job['contract']['render'],blender='4.5.3 LTS',benchmark_eligible=False)
    _exact({k:capture.get(k) for k in required}, required)
    value = dict(schema=SIDECAR, task_id='D3.4', context_sha256=context_sha256,
        binding_sha256=context['binding_sha256'], accepted_receipt_sha256=sha(data['accepted']),
        job_sha256=context['job_sha256'], submission_binding=binding,
        capture_metadata_sha256=sha(raw), runtime_files=context['runtime_files'],
        capture_payload_verified=False, reference_payload_verified=False, runtime_qualified=False)
    if context['schema'] == CONTEXT_V2:
        value.update(schema=SIDECAR_V2, native_receipt=native)
    sidecar=plain(context['sidecar'])
    with sidecar.open('xb') as stream: stream.write(canonical(value)+b'\n')
    return value


def verify_capture_sidecar(capture_root, sidecar_path, *, sidecar_sha256, context_path,
                           context_sha256, job, accepted_files):
    """Judge-side metadata authentication only; never inspect/open accepted blend."""
    context, data, trusted, profile = load_context(context_path, context_sha256, sidecar_must_be_absent=False)
    bound_job = {k:v for k,v in job.items() if k != 'accepted_receipt'} if context['schema'] == CONTEXT_V2 else job
    if sha(canonical(bound_job)) != context['job_sha256']:
        raise ContractError('Judge job/context identity differs')
    from caesrbench.harbor.d3_submission_policy import validate_submission_policy
    policy = validate_submission_policy(data['policy'], trusted=trusted, profile=profile,
        contract_bytes=data['contract'], schedule_bytes=data['schedule'])
    accepted = _json(data['accepted'])
    if (accepted.get('task_id') != 'D3.4' or accepted.get('profile_sha256') != profile.sha256
            or accepted.get('binding_sha256') != context['binding_sha256']):
        raise ContractError('Judge accepted identity differs')
    _exact(accepted_files, accepted['files'])
    record_raw = read(dict(path=str(plain(str(Path(capture_root)/'capture.json'))),
                           sha256=_json(read(dict(path=str(sidecar_path), sha256=sidecar_sha256)))['capture_metadata_sha256']))
    record = _json(record_raw)
    sidecar = _json(read(dict(path=str(sidecar_path), sha256=sidecar_sha256)))
    native = record['package']
    from caesrbench.domains.construction_artifact import _receipt_digest, SEPARATE_RECEIPT_VERSION
    files = {r['path']:r['sha256'] for r in accepted_files}
    if len(accepted_files) != 3 or len(files) != 3 or files != {k:v['sha256'] for k,v in native['files'].items()}:
        raise ContractError('Judge capture/native/accepted files differ')
    expected_binding = dict(schema=SEPARATE_RECEIPT_VERSION, task_id='D3.4', profile_sha256=profile.sha256,
        source_release_sha256=trusted.source_release_sha256, source_public_inventory_sha256=trusted.source_public_inventory_sha256,
        science_contract_sha256=policy.science_contract_sha256,evaluation_schedule_sha256=policy.evaluation_schedule_sha256,
        submission_policy_sha256=policy.policy_sha256,native_receipt_sha256=_receipt_digest(native))
    expected = dict(schema=SIDECAR, task_id='D3.4',context_sha256=context_sha256,
        binding_sha256=context['binding_sha256'],accepted_receipt_sha256=sha(data['accepted']),
        job_sha256=context['job_sha256'],submission_binding=expected_binding,capture_metadata_sha256=sha(record_raw),
        runtime_files=context['runtime_files'],capture_payload_verified=False,reference_payload_verified=False,runtime_qualified=False)
    if context['schema'] == CONTEXT_V2: expected.update(schema=SIDECAR_V2,native_receipt=native)
    else: _exact(native,_json(data['native_receipt']))
    _exact(sidecar,expected)
    _exact(job['contract'],_json(data['contract']));_exact(job['evaluation_schedule'],_json(data['schedule']))
    required=dict(version='d3-native-samples-v2',task_id='D3.4',package=native,
        contract_sha256=policy.science_contract_sha256,evaluation_schedule_sha256=policy.evaluation_schedule_sha256,
        render_policy=job['contract']['render'],blender='4.5.3 LTS',benchmark_eligible=False)
    _exact({k:record.get(k) for k in required},required)
    return dict(passed=True,scope='capture-sidecar-metadata-only',capture_parser_bytes=256*1024**2)
