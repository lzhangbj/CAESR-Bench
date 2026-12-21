"""Static accepted native-scene receipts; no submitted code or Blender is opened."""
import hashlib
import json
from pathlib import Path
from caesrbench.domains.construction_artifact import inspect_package as native_inspect
from caesrbench.tasks.d3_construction.contract import validate_contract


def inspect_package(root, spec):
    spec = validate_contract(spec)
    receipt, _ = native_inspect(root, spec)
    return {'profile': spec['profile'], 'files': {k: v['sha256'] for k, v in receipt['files'].items()},
            'total_bytes': receipt['bytes']}


def inspect_snapshot(root, spec):
    value = inspect_package(root, spec)
    return dict(value, digest=hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',', ':')).encode()).hexdigest())


def worker_validator(spec):
    validate_contract(spec)
    return ('from caesrbench.runtime.d3_construction_submission import inspect_package as _inspect\n'
            'SPEC = '+repr(spec)+'\ndef inspect_package(root):\n    return _inspect(root, SPEC)\n').encode()


def supervisor_validator_sources():
    package = Path(__file__).resolve().parents[1]
    paths = ('tasks/c1_scoring.py', 'runtime/d3_construction_submission.py', 'domains/construction_artifact.py',
             'domains/construction_camera.py', 'domains/mesh_scene.py',
             'domains/camera_projection.py', 'domains/scene_limits.py',
             'tasks/d3_construction/dress.py',
             'tasks/d3_construction/dress_reconstruction_policy.py',

             'tasks/d3_construction/contract.py', 'tasks/d3_construction/horse_contract.py',
             'tasks/d3_construction/horse_images.py',
             'tasks/d3_construction/landscape_policy.py', 'tasks/d3_construction/evaluation_schedule.py',

             'tasks/d3_construction/landscape_requirements_v2.json')
    result = {'src/caesrbench/__init__.py': ''}
    for name in paths:
        result['src/caesrbench/'+name] = (package/name).read_text()
        parent = Path(name).parent
        while str(parent) != '.':
            result['src/caesrbench/'+parent.as_posix()+'/__init__.py'] = ''
            parent = parent.parent
    return result


def public_binding(public):
    from caesrbench.tasks.d3_construction.case_audit import audit_public
    from caesrbench.tasks.d3_construction.contract import read_json
    audit=audit_public(public)
    if not audit['passed']:raise ValueError('Public evidence audit failed')
    spec=validate_contract(read_json(Path(public)/'scene_contract.json'))
    from caesrbench.tasks.d3_construction.scoring_policy import contract_policy_digest
    return {'scoring_policy_sha256':contract_policy_digest(spec),'contract_sha256':hashlib.sha256(json.dumps(spec,sort_keys=True,allow_nan=False).encode()).hexdigest(),
            'public_source_sha256':hashlib.sha256(json.dumps(audit['files'],sort_keys=True).encode()).hexdigest()}


def bind_receipt(native_receipt, binding, *, acceptance=None):
    """Controller-owned envelope; maintainer probes explicitly identify their origin."""
    return dict(version='d3-construction-accepted-v1',native=native_receipt,binding=binding,
                acceptance=acceptance or {'origin':'maintainer_inspected_fixture_not_agent_submission'})


def verify_bound_receipt(receipt,public):
    if not isinstance(receipt,dict) or receipt.get('version')!='d3-construction-accepted-v1':
        raise ValueError('Case-bound native acceptance receipt required')
    if receipt.get('binding')!=public_binding(public):raise ValueError('Accepted receipt public case/contract is stale')
    return receipt['native']


def inspect_package_separate(root, *, trusted, profile, policy_bytes, contract_bytes,
                             schedule_bytes, task_policy_bytes=None):
    """Explicit new interface; legacy generated checkers are intentionally unchanged."""
    from caesrbench.domains.construction_artifact import inspect_package_separate as inspect
    native, _, binding = inspect(root, trusted=trusted, profile=profile, policy_bytes=policy_bytes,
        contract_bytes=contract_bytes, schedule_bytes=schedule_bytes, task_policy_bytes=task_policy_bytes)
    return dict(profile=profile.data['profile'], files={k:v['sha256'] for k,v in native['files'].items()},
        total_bytes=native['bytes'], native_receipt=native, submission_binding=binding)


def inspect_snapshot_separate(root, **trusted_inputs):
    """Bind the complete new envelope without changing the native v2 receipt."""
    value = inspect_package_separate(root, **trusted_inputs)
    return dict(value, digest=hashlib.sha256(json.dumps(value, sort_keys=True,
        separators=(',', ':'), allow_nan=False).encode()).hexdigest())
