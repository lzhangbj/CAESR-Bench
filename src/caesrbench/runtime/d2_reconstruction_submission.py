"""Static receipts for directly submitted numeric D2 scenes.

Acceptance checks paths, byte limits and hashes without executing submitted code.
Scene semantics are independently validated inside the judge.
"""
import hashlib
import json
from pathlib import Path

from caesrbench.domains.scene_limits import MANIFEST_BYTES
from caesrbench.tasks.d1_1_primitive_scene.blender_submission import inspect_package as _inspect


ENTRYPOINT = 'reconstruction.json'
STAGES = ('development', 'judge')
SCENE_POLICY = 'd2-direct-scene-v1'


def scene_policy():
    return dict(version=SCENE_POLICY, entrypoint=ENTRYPOINT,
                export_stage='development', stages=list(STAGES))


def validate_submission_policy(contract):
    # Older scientific cases may be copied into a new runtime candidate. Their
    # metric/geometry contracts need no rewrite; the v2 runtime owns transport.
    policy = contract.get('submission_policy')
    if policy is not None and policy != scene_policy():
        raise ValueError('Unsupported direct scene submission policy')


def profile_id(task_id):
    if task_id not in ('D2.1', 'D2.2', 'D2.3', 'D2.4', 'D2.5'):
        raise ValueError('Unknown D2 reconstruction task')
    return task_id.lower() + '-direct-reconstruction-v2'


def inspect_package(root, task_id, *, require_manifest=True):
    return _inspect(root, require_manifest=require_manifest,
                    profile=profile_id(task_id), entrypoint=ENTRYPOINT,
                    package_bytes=512 * 1024**2)


def seal_package(root, task_id):
    result = inspect_package(root, task_id, require_manifest=False)
    manifest = {'profile': profile_id(task_id), 'entrypoint': ENTRYPOINT,
                'files': {name: digest for name, digest in result['files'].items()
                          if name != 'submission.json'}}
    path = Path(root) / 'submission.json'
    if path.is_symlink():
        raise ValueError('Manifest must not be a link')
    encoded = (json.dumps(manifest, indent=2, ensure_ascii=False) + '\n').encode()
    if len(encoded) > MANIFEST_BYTES:
        raise ValueError('Manifest too large')
    path.write_bytes(encoded)
    return inspect_package(root, task_id)


def inspect_snapshot(root, task_id):
    result = inspect_package(root, task_id)
    digest = hashlib.sha256(json.dumps(result, sort_keys=True,
                                       separators=(',', ':')).encode()).hexdigest()
    return {'path': str(Path(root).absolute()), 'digest': digest, **result}


def worker_validator(task_id):
    profile_id(task_id)
    return ('from caesrbench.runtime.d2_reconstruction_submission import inspect_package as _inspect\n'
            'def inspect_package(root):\n'
            f'    return _inspect(root, {task_id!r})\n').encode()


def supervisor_validator_sources():
    """Provision dependencies into the worker's already imported trusted package."""
    package = Path(__file__).resolve().parents[1]
    modules = ('runtime/d2_reconstruction_submission.py',
               'tasks/d1_1_primitive_scene/blender_submission.py',
               'domains/scene_limits.py')
    sources = {'src/caesrbench/__init__.py': ''}
    for name in modules:
        sources['src/caesrbench/' + name] = (package / name).read_text()
        parent = Path(name).parent
        while str(parent) != '.':
            sources['src/caesrbench/' + parent.as_posix() + '/__init__.py'] = ''
            parent = parent.parent
    return sources
