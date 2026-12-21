"""Standalone C2 development wrapper for the unchanged command supervisor.

The trusted development controller serializes tool commands and supplies their
remaining time from one original 3600-second deadline. This wrapper creates no
deadline and retains the original cancellation/descendant cleanup machinery.
"""
import importlib.util
import json
from pathlib import Path

BASE = Path('/workspace/session')


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def ready():
    marker = BASE / 'ordinary-stage.json'
    if (any(p.is_symlink() for p in (marker, *marker.parents))
            or marker.stat().st_size > 65536):
        raise ValueError('Untrusted development projection marker')
    value = json.loads(marker.read_text())
    if (value.get('schema') != 'harbor-c2-ordinary-inputs-v1'
            or value.get('state') != 'ready' or value.get('stage_id') != 'development'
            or value.get('development_schema') != 'harbor-artifact-development-v1'
            or value.get('input_storage') != 'runtime'
            or not set(value.get('mounts', {})) <= {'/public', '/opt/share'}):
        raise ValueError('Exact public-only development projection required')
    return value


def main():
    ready()
    worker = load('development_original_worker', BASE / 'ordinary-session-worker.py')
    mounts = load('development_mounts', BASE / 'development-mounts.py')
    worker.__file__ = '/workspace/worker.py'
    worker.harbor_stage_mounts = mounts.stage_mounts
    execute = worker.execute
    def command(request):
        ready()
        return execute(dict(request, argv=['/usr/bin/ordinary-exec', *request['argv']]))
    worker.execute = command
    worker.main()


if __name__ == '__main__':
    main()
