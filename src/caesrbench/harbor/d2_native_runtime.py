"""Explicit offline dependencies for D2.2–D2.5 native judges.

This seals renderer/scientific installer inputs, not the outer OS or GPU driver.
The historical D2.1 provisioning recipe is deliberately unchanged.
"""
import hashlib
import json
from pathlib import Path
import shutil
import urllib.request

from .schema import ContractError, FileIdentity, canonical_bytes

KIND = 'harbor-d2-offline-provisioning-v1'
TASKS = ('D2.2', 'D2.3', 'D2.4', 'D2.5')


def assets(task_id):
    if task_id not in TASKS: raise ContractError('Unsupported offline D2 task')
    from caesrbench.runtime.probes import blender_runtime as b, scientific_runtime as s
    from caesrbench.runtime.d2_reconstruction_stages import FCL_WHEEL
    if b.VERSION != '4.5.3': raise ContractError('Exact Blender 4.5.3 required')
    result = {b.ARCHIVE_SHA256: dict(urls=[b.URL], max_bytes=500*1024**2, role='blender')}
    for abi, path, sha in (*s.WHEELS, *((FCL_WHEEL,) if task_id == 'D2.2' else ())):
        result[sha] = dict(urls=[s.PREFIX+path], max_bytes=64*1024**2, role=abi)
    for path, sha, _ in b.SYSTEM_PACKAGES:
        result[sha] = dict(urls=['https://'+host+'/ubuntu/'+path for host in ('archive.ubuntu.com','security.ubuntu.com')],
                           max_bytes=1024**2, role='system-library')
    return result


def fetch_assets(destination, task_id):
    """Maintainer-only explicit bounded download; no installer or task execution."""
    from .artifact_backend import _plain, _sha
    root = _plain(destination); root.mkdir(parents=True, exist_ok=True)
    reports = {}
    for sha, row in assets(task_id).items():
        target = root/sha
        if not target.exists():
            partial = root/(sha+'.partial')
            try:
                with urllib.request.urlopen(row['urls'][0], timeout=60) as incoming, partial.open('xb') as out:
                    total = 0
                    while block := incoming.read(1024**2):
                        total += len(block)
                        if total > row['max_bytes']: raise ContractError('Pinned download exceeds bound')
                        out.write(block)
                if _sha(partial) != sha: raise ContractError('Pinned download digest mismatch')
                partial.rename(target)
            finally:
                partial.unlink(missing_ok=True)
        if target.is_symlink() or target.stat().st_size > row['max_bytes'] or _sha(target) != sha:
            raise ContractError('Invalid offline asset cache')
        reports[sha] = dict(bytes=target.stat().st_size, **row)
    return reports


def prepare_d2_runtime(destination, profile, *, asset_cache):
    from .artifact_backend import RuntimeBundle, _plain, _sha, MIB
    from caesrbench.runtime.d2_reconstruction_stages import _provisioning_files
    from caesrbench.runtime.probes import blender_runtime
    task = profile.task_id
    catalogue = assets(task)
    cache = _plain(asset_cache)
    for sha, row in catalogue.items():
        FileIdentity(sha, sha).verify(cache)
        if (cache/sha).stat().st_size > row['max_bytes']: raise ContractError('Offline asset exceeds bound')
    stage = next(s.data for s in profile.stages if s.stage_id == 'judge')
    payload = _provisioning_files(task, 'judge')
    old = b'assert resource.getrlimit(resource.RLIMIT_FSIZE)==(34359738368,34359738368)'
    limit = stage['resources']['workspace_mib']*MIB
    if payload['warmup.py'].count(old) != 1: raise ContractError('Original warmup changed; review required')
    payload['warmup.py'] = payload['warmup.py'].replace(old,
        f'assert resource.getrlimit(resource.RLIMIT_FSIZE)==({limit},{limit})'.encode())
    payload['offline_renderer.py'] = Path(blender_runtime.__file__).read_bytes()
    payload['offline_install.py'] = Path(__file__).with_name('d2_native_install.py').read_bytes()
    root = _plain(destination); root.mkdir(parents=True, exist_ok=False)
    for name, raw in payload.items(): (root/name).write_bytes(raw)
    (root/'assets').mkdir()
    for sha in catalogue: shutil.copyfile(cache/sha, root/'assets'/sha)
    manifest = dict(kind=KIND, task_id=task, profile_sha256=profile.sha256,
        blender_version=blender_runtime.VERSION, blender_archive_sha256=blender_runtime.ARCHIVE_SHA256,
        assets=catalogue, provisioning_files=sorted(payload),
        files={str(p.relative_to(root)):_sha(p) for p in root.rglob('*') if p.is_file()},
        provisioning_network='offline exact URL allowlist; no download fallback',
        source_warmup_fsize=34359738368, target_warmup_fsize=limit, qualified=False,
        os_and_gpu_driver_sealed=False)
    path=root/'runtime_manifest.json'; path.write_bytes(canonical_bytes(manifest)+b'\n')
    result=RuntimeBundle(root,FileIdentity(path.name,_sha(path)),KIND); result.verify()
    return result


def validate_manifest(data):
    task = data.get('task_id')
    if (data.get('kind') != KIND or task not in TASKS or data.get('blender_version') != '4.5.3'
            or data.get('assets') != assets(task)):
        raise ContractError('Incorrect offline D2 provisioning identity')
    if not isinstance(data.get('files'),dict):raise ContractError('Missing offline file inventory')
    expected = {'assets/'+sha:sha for sha in data['assets']}
    if any(data['files'].get(path) != sha for path,sha in expected.items()):
        raise ContractError('Offline asset inventory differs from original pinned sources')
    provision = data.get('provisioning_files')
    if (not isinstance(provision,list) or len(set(provision)) != len(provision)
            or set(data['files']) != set(provision)|set(expected)
            or not {'offline_install.py','offline_renderer.py','scientific_runtime.py','warmup.py'} <= set(provision)):
        raise ContractError('Incomplete offline provisioning files')


if __name__ == '__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('command',choices=['fetch','prepare'])
    p.add_argument('--task',required=True,choices=TASKS);p.add_argument('--cache',required=True)
    p.add_argument('--output');a=p.parse_args()
    if a.command=='fetch': print(json.dumps(fetch_assets(a.cache,a.task),sort_keys=True))
    else:
        if not a.output:p.error('--output required for prepare')
        from .registry import load_profiles
        profiles=load_profiles(revision='round2')
        print(json.dumps(prepare_d2_runtime(a.output,profiles[a.task],asset_cache=a.cache).identity,sort_keys=True))
