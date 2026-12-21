"""Standalone public-only D5 development commands on the original worker clock."""
import importlib.util
import json
from pathlib import Path
import stat

BASE = Path('/workspace/session')


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def ready(base=BASE):
    path = base / 'ordinary-stage.json'
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('Linked D5 development marker')
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 65536:
        raise ValueError('Invalid D5 development marker')
    value = json.loads(path.read_bytes())
    if (value.get('schema') != 'harbor-c2-ordinary-inputs-v1'
            or value.get('state') != 'ready' or value.get('task_id') not in ('D5.1', 'D5.3')
            or value.get('stage_id') != 'development'
            or value.get('development_schema') != 'harbor-artifact-development-v1'
            or value.get('input_storage') != 'runtime' or value.get('mounts') != {'/public': 'public'}):
        raise ValueError('Exact D5 public-only development projection required')
    return value


def stage_mounts(ordinary, legacy, *, base=BASE, runtime=Path('/runtime')):
    value = ready(base)
    mounts = ordinary.stage_mounts(base, runtime)
    if len(mounts) != 1 or mounts[0]['destination'] != '/public':
        raise ValueError('D5 development exposed an undeclared namespace')
    if value['task_id'] == 'D5.3':
        mounts.append(legacy.extra_mount(base, runtime))
    return mounts


def execute(worker, assigned, original_execute, request, *, base=BASE):
    value = ready(base)
    if worker.execution_profile().gpu_count != 1:
        raise ValueError('Original D5 development assigned H100 required')
    if 'gpu_devices' in request and request['gpu_devices'] is not True:
        raise ValueError('D5 development GPU visibility cannot be disabled')
    prepared = assigned.prepared_gpu(base)
    result = original_execute(dict(request, argv=['/usr/bin/ordinary-exec', *request['argv']], gpu_devices=True))
    result['d5_development'] = dict(task_id=value['task_id'], selected_uuid=prepared['selected_uuid'],
        guest_gpu_devices_exposed=1, original_activity_deadline_unchanged=True,
        public_only=True, extra_readonly=value['task_id'] == 'D5.3', qualification_passed=False)
    return result


def main():
    ready()
    ordinary = load('d5_development_mounts', BASE / 'd5-ordinary-worker.py')
    legacy = load('d5_development_extra', BASE / 'd5-development-extra.py')
    assigned = load('d5_development_assigned', BASE / 'd5-development-assigned.py')
    worker = load('d5_development_original', BASE / 'ordinary-session-worker.py')
    worker.__file__ = '/workspace/worker.py'
    worker.harbor_stage_mounts = lambda: stage_mounts(ordinary, legacy)
    original = worker.execute
    worker.execute = lambda request: execute(worker, assigned, original, request)
    worker.main()


if __name__ == '__main__':
    main()
