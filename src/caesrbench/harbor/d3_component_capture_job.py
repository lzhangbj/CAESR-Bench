"""Explicit D3.2 component context; no allocation, Blender or candidate switches."""
import importlib
import importlib.util
import json
from pathlib import Path
import sys

from .d3_capture_job import canonical, plain, read, sha
from .d3_submission_policy import TrustedSource, _exact, _hash, _json
from .schema import ContractError, TaskProfile

CONTEXT = 'harbor-d32-component-context-v1'
SIDECAR = 'harbor-d32-component-sidecar-v1'
PAIRED = 'harbor-d32-paired-sidecar-v1'
REQUIRED = ('caesrbench.harbor.d3_component_capture_job','caesrbench.harbor.d3_capture_job',
    'caesrbench.harbor.d3_submission_policy','caesrbench.harbor.schema',
    'caesrbench.harbor.d32_component_inspector','caesrbench.domains.construction_worker',
    'caesrbench.domains.construction_reference_worker',
    'caesrbench.tasks.d3_construction.contract','caesrbench.tasks.d3_construction.evaluation_schedule')


def relevant(name):
    return name in REQUIRED or name.startswith(('caesrbench.tasks.','caesrbench.domains.'))


def _bounded(path):
    path=plain(str(path))
    if not path.is_file() or path.stat().st_size>4*1024**2:
        raise ContractError('Component metadata byte bound')
    raw=path.read_bytes()
    if len(raw)>4*1024**2:raise ContractError('Component metadata byte bound')
    return raw


def verify_runtime(records):
    if type(records) is not dict or not set(REQUIRED)<=set(records) or len(records)>160:
        raise ContractError('Complete selected component runtime required')
    if any(not relevant(name) for name in records):raise ContractError('Unexpected component runtime pin')
    if sum(len(read(row)) for row in records.values())>16*1024**2:
        raise ContractError('Component runtime source bound')
    for name in REQUIRED:
        spec=importlib.util.find_spec(name)
        if spec is None or spec.origin!=records[name]['path']:
            raise ContractError('Component runtime origin mismatch: '+name)
        importlib.import_module(name)
    for name,module in tuple(sys.modules.items()):
        if not relevant(name) or getattr(module,'__file__',None) is None:continue
        row=records.get(name)
        if row is None or str(plain(module.__file__))!=row['path'] or module.__spec__.origin!=module.__file__:
            raise ContractError('Mixed or unbound component source: '+name)
        read(row)


def load_context(pair, stage_kind):
    context=_json(read(dict(path=pair[0],sha256=pair[1])))
    fields={'schema','task_id','stage_kind','binding_sha256','submission','output','sidecar',
            'job_sha256','inputs','runtime_files','geometry','paired_output'}
    if set(context)!=fields or context['schema']!=CONTEXT or context['task_id']!='D3.2' or context['stage_kind']!=stage_kind:
        raise ContractError('Explicit matching component stage context required')
    if stage_kind not in ('geometry','appearance'):raise ContractError('Unknown component stage')
    for k in ('binding_sha256','job_sha256'):_hash(context[k])
    if set(context['inputs'])!={'trusted_source','profile','policy','contract','schedule','task_policy','accepted'}:
        raise ContractError('Original component policy/context inputs required')
    data={k:read(v) for k,v in context['inputs'].items()}
    trusted=TrustedSource(**_json(data['trusted_source']));profile=TaskProfile.from_dict(_json(data['profile']))
    if trusted.task_id!='D3.2' or profile.task_id!='D3.2':raise ContractError('Wrong component task')
    verify_runtime(context['runtime_files'])
    from .d3_submission_policy import validate_submission_policy
    policy=validate_submission_policy(data['policy'],trusted=trusted,profile=profile,
        contract_bytes=data['contract'],schedule_bytes=data['schedule'],task_policy_bytes=data['task_policy'])
    accepted=_json(data['accepted'])
    if any(accepted.get(k)!=v for k,v in dict(task_id='D3.2',profile_sha256=profile.sha256,
                                            binding_sha256=context['binding_sha256']).items()):
        raise ContractError('Component accepted identity differs')
    if stage_kind=='geometry' and (context['geometry'] is not None or context['paired_output'] is not None):
        raise ContractError('Geometry cannot consume a predecessor')
    if stage_kind=='appearance':
        geometry=context['geometry']
        if type(geometry) is not dict or set(geometry)!={'capture','sidecar','context_sha256'}:
            raise ContractError('Authenticated geometry predecessor required')
        _hash(geometry['context_sha256']);plain(geometry['capture']);plain(geometry['sidecar']);plain(context['paired_output'])
    return context,data,policy,accepted


def _job(context,data,job):
    original={k:v for k,v in job.items() if k!='accepted_receipt'}
    if sha(canonical(original))!=context['job_sha256']:
        raise ContractError('Component scientific job differs')
    _exact(job['contract'],_json(data['contract']))
    _exact(job['evaluation_schedule'],_json(data['schedule']))
    if context['stage_kind']=='geometry' and job.get('reference_geometry_only') is not True:
        raise ContractError('Original component geometry mode required')
    if context['stage_kind']=='appearance' and (job.get('reference_appearance_capture') is not True or job.get('purpose')!='declared'):
        raise ContractError('Original declared component appearance required')


def _native(native,accepted):
    files={r['path']:r['sha256'] for r in accepted['files']}
    if len(accepted['files'])!=3 or set(files)!={'scene.blend','mapping.json','summary.md'} or files!={n:v['sha256'] for n,v in native['files'].items()}:
        raise ContractError('Component native/accepted files differ')


def _geometry(context,data,policy,accepted,native):
    g=context['geometry'];record_path=plain(str(Path(g['capture'])/'capture.json'))
    raw=_bounded(record_path)
    record=_json(raw);sidecar=_json(_bounded(g['sidecar']))
    expected=dict(schema=SIDECAR,task_id='D3.2',stage_kind='geometry',context_sha256=g['context_sha256'],
        binding_sha256=context['binding_sha256'],accepted_receipt_sha256=sha(data['accepted']),
        submission_policy_sha256=policy.policy_sha256,science_contract_sha256=policy.science_contract_sha256,
        capture_metadata_sha256=sha(raw),native_receipt=native)
    _exact(sidecar,expected)
    if record.get('package')!=native or record.get('contract_sha256')!=policy.science_contract_sha256 or record.get('task_id')!='D3.2':
        raise ContractError('Geometry predecessor science/acceptance differs')
    return sidecar


def inspect_component_package(submission,job,output,*,stage_kind,trusted_context):
    context,data,policy,accepted=load_context(trusted_context,stage_kind);_job(context,data,job)
    if str(plain(submission))!=context['submission'] or str(plain(output))!=context['output']:
        raise ContractError('Component package/output path differs')
    for path in plain(submission).iterdir():
        if path.stat().st_mode & 0o222:raise ContractError('Component accepted snapshot must be read-only')
    from .d32_component_inspector import inspect_package
    native,mapping=inspect_package(submission,job['contract']);_native(native,accepted)
    if 'accepted_receipt' in job:_exact(job['accepted_receipt'],native)
    if stage_kind=='appearance':_geometry(context,data,policy,accepted,native)
    return native,mapping


def write_raw_sidecar(submission,job,output,native,*,stage_kind,trusted_context):
    actual,_=inspect_component_package(submission,job,output,stage_kind=stage_kind,trusted_context=trusted_context)
    _exact(actual,native);context,data,policy,_=load_context(trusted_context,stage_kind)
    name='capture.json' if stage_kind=='geometry' else 'capture_manifest.json'
    raw=_bounded(Path(output)/name)
    record=_json(raw)
    if record.get('package')!=native or record.get('task_id')!='D3.2':raise ContractError('Component capture identity differs')
    if stage_kind=='appearance':
        from caesrbench.tasks.c1_scoring import digest
        if record.get('job_sha256')!=digest(job):raise ContractError('Original appearance job hash differs')
    elif record.get('contract_sha256')!=policy.science_contract_sha256:
        raise ContractError('Original geometry contract hash differs')
    result=dict(schema=SIDECAR,task_id='D3.2',stage_kind=stage_kind,context_sha256=trusted_context[1],
        binding_sha256=context['binding_sha256'],accepted_receipt_sha256=sha(data['accepted']),
        submission_policy_sha256=policy.policy_sha256,science_contract_sha256=policy.science_contract_sha256,
        capture_metadata_sha256=sha(raw),native_receipt=native)
    target=plain(context['sidecar'])
    with target.open('xb') as stream:stream.write(canonical(result)+b'\n')
    return result


def finish_pairing(pair, job, native, *, output):
    """Seal original declared pairing metadata; science inventory stays untouched."""
    context,data,policy,accepted=load_context(pair,'appearance');_job(context,data,job)
    if str(plain(output))!=context['paired_output']:
        raise ContractError('Component paired output differs')
    _native(native,accepted);_geometry(context,data,policy,accepted,native)
    raw_sidecar=_json(_bounded(context['sidecar']))
    raw_capture=_bounded(Path(context['output'])/'capture_manifest.json')
    expected=dict(schema=SIDECAR,task_id='D3.2',stage_kind='appearance',context_sha256=pair[1],
        binding_sha256=context['binding_sha256'],accepted_receipt_sha256=sha(data['accepted']),
        submission_policy_sha256=policy.policy_sha256,science_contract_sha256=policy.science_contract_sha256,
        capture_metadata_sha256=sha(raw_capture),native_receipt=native)
    _exact(raw_sidecar,expected)
    metadata={name:sha(_bounded(Path(output)/name)) for name in
        ('appearance/capture_manifest.json','appearance/alignment_manifest.json','binding.json')}
    value=dict(schema=PAIRED,context_sha256=pair[1],geometry_context_sha256=context['geometry']['context_sha256'],
        geometry_sidecar_sha256=sha(_bounded(context['geometry']['sidecar'])),
        appearance_sidecar=raw_sidecar,paired_metadata=metadata)
    with (plain(output)/'component-binding.json').open('xb') as stream:
        stream.write(canonical(value)+b'\n')
    return value


def verify_pairing(proof, *, capture, geometry, binding_path, accepted_files):
    """Authenticate transported dual-stage proofs before calling original numeric code."""
    context,data,policy,accepted=load_context((proof['context_path'],proof['context_sha256']),'appearance')
    _job(context,data,proof['job'])
    value=_json(read(dict(path=proof['paired_sidecar'],sha256=proof['paired_sidecar_sha256'])))
    raw=value.get('appearance_sidecar',{});native=raw.get('native_receipt',{})
    _native(native,accepted)
    if accepted_files!=accepted['files']:raise ContractError('Numeric accepted file identity differs')
    geometry_raw=_bounded(Path(geometry)/'capture.json')
    geometry_sidecar=read(dict(path=proof['geometry_sidecar'],sha256=proof['geometry_sidecar_sha256']))
    expected_geometry=dict(schema=SIDECAR,task_id='D3.2',stage_kind='geometry',
        context_sha256=context['geometry']['context_sha256'],binding_sha256=context['binding_sha256'],
        accepted_receipt_sha256=sha(data['accepted']),submission_policy_sha256=policy.policy_sha256,
        science_contract_sha256=policy.science_contract_sha256,capture_metadata_sha256=sha(geometry_raw),native_receipt=native)
    _exact(_json(geometry_sidecar),expected_geometry)
    record=_json(geometry_raw)
    if record.get('package')!=native or record.get('contract_sha256')!=policy.science_contract_sha256 or record.get('task_id')!='D3.2':
        raise ContractError('Numeric geometry science identity differs')
    expected_raw=dict(expected_geometry,stage_kind='appearance',context_sha256=proof['context_sha256'],
        capture_metadata_sha256=raw.get('capture_metadata_sha256'))
    _hash(expected_raw['capture_metadata_sha256']);_exact(raw,expected_raw)
    metadata={'appearance/capture_manifest.json':sha(_bounded(Path(capture)/'capture_manifest.json')),
        'appearance/alignment_manifest.json':sha(_bounded(Path(capture)/'alignment_manifest.json')),
        'binding.json':sha(_bounded(binding_path))}
    _exact(value,dict(schema=PAIRED,context_sha256=proof['context_sha256'],
        geometry_context_sha256=context['geometry']['context_sha256'],geometry_sidecar_sha256=sha(geometry_sidecar),
        appearance_sidecar=raw,paired_metadata=metadata))
    return native
