"""Controller-only public evidence streaming, without changing artifact quotas.

Each RPC carries at most one MiB. Only curated public paths can be published.
The worker accepts files before any setup/agent execution and hashes actual bytes.
"""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import stat

from caesrbench.runtime.artifact_transport import safe_name, open_file, CHUNK_BYTES
from caesrbench.runtime.d2_profiles import PUBLIC_BYTES as D2_PUBLIC_BYTES

# Static profiles carry only RGB evidence and the curated executable interface.
PUBLIC_BYTES = {**dict.fromkeys(('D3.1','D3.2','D3.3','D3.4','D3.5'), 2048), **D2_PUBLIC_BYTES, **dict.fromkeys(('D1.2', 'D1.3', 'D1.4', 'D1.5'), 64)}
CONSTRUCTION_PROFILES = {f'd3.{i}-construction-v2-candidate' for i in range(1, 6)} | {
    'd3.3-observable-exterior-v1-candidate',
    'd3.4-dress-reconstruction-v2-candidate',
    'd3.5-horse-images-v1-candidate', 'd3.2-workshop-interior-v2-candidate',
    'd3.1-landscape-requirements-v2-candidate'}
PUBLIC_BYTES.update(dict.fromkeys(CONSTRUCTION_PROFILES, 2048))
PUBLIC_BYTES['D1.3'] = 256  # 64 original-derived 2048-pixel full-scene lounge PNGs and SDK.

ROOT_FILES = {'TASK.md', 'budget.json', 'assets.json', 'scene_contract.json',
              'cameras.json', 'observations.json', 'task_profile.json', 'identity_anchors.json',
              'scoring_policy.json', 'target_identities.json', 'template_provenance.json'}
# Public measurement conventions, not held-out measurements or a JSON subtree.
TASK_ROOT_FILES = {'D2.3': {'object_fiducials.json'},
                   'D2.5': {'box_adapter.json'}}
for _task in ('D2.1','D2.2','D2.3','D2.4','D2.5'):
    TASK_ROOT_FILES.setdefault(_task,set()).add('category_scoring.json')
PREFIXES = ('observations/', 'assets/', 'identity/', 'interface/')


def public_name(name, task_id=None):
    safe_name(name)
    if task_id in CONSTRUCTION_PROFILES:
        parts = Path(name).parts
        if any(p in {'private', 'source', 'sources', '__pycache__'} for p in parts):
            raise ValueError('Private path in construction public evidence')
        if name.startswith('interface/'):
            # Bundled public requirement data is imported by the common contract
            # module, including when packaging robot/dress/horse interfaces.
            public_data = {'interface/caesrbench/tasks/d3_construction/landscape_requirements_v2.json'}
            if Path(name).suffix not in {'.py', '.md'} and name not in public_data:
                raise ValueError('Construction interface file type')
        elif task_id=='d3.5-horse-images-v1-candidate' and Path(name).suffix.lower()=='.blend':
            raise ValueError('Image-only horse public inputs prohibit native geometry')
        elif Path(name).suffix.lower() not in {'.json', '.md', '.txt', '.png', '.jpg', '.jpeg', '.svg', '.mp4', '.blend'}:
            raise ValueError('Construction evidence file type')
        return name
    # Generic model-space bases are public inputs, not an unrestricted subtree.
    # Admit only flat named NPZ assets and their single explanatory README.
    shape_basis = (name == 'shape_bases/README.md' or
                   re.fullmatch(r'shape_bases/[A-Za-z0-9][A-Za-z0-9_-]*\.npz', name) is not None)
    if (name not in ROOT_FILES and name not in TASK_ROOT_FILES.get(task_id, ())
            and not name.startswith(PREFIXES) and not shape_basis):
        raise ValueError('file outside public evidence allowlist')
    return name


def inventory(root, task_id):
    limit = PUBLIC_BYTES[task_id] * 1024**2
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        raise ValueError('public root must be an ordinary directory')
    result, total = {}, 0
    for directory, dirs, files in os.walk(root, followlinks=False):
        for name in dirs:
            if (Path(directory)/name).is_symlink():
                raise ValueError('public symlink directory')
        for name in sorted(files):
            path = Path(directory)/name
            relative = public_name(path.relative_to(root).as_posix(), task_id)
            fd = open_file(root, relative)
            with os.fdopen(fd, 'rb') as stream:
                before = os.fstat(stream.fileno())
                digest, size = hashlib.sha256(), 0
                while block := stream.read(CHUNK_BYTES):
                    size += len(block); total += len(block)
                    if total > limit:
                        raise ValueError('public evidence byte limit')
                    digest.update(block)
                after = os.fstat(stream.fileno())
                if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns) or size != before.st_size:
                    raise ValueError('public evidence changed while hashing')
            result[relative] = {'bytes': size, 'sha256': digest.hexdigest()}
    if not result:
        raise ValueError('empty public package')
    return result


def manifest_digest(manifest):
    return hashlib.sha256(json.dumps(manifest, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def receive(base, root, work, request):
    """Trusted worker protocol; never available as an agent tool."""
    base, root, work = Path(base), Path(root), Path(work)
    if any((base/name).exists() for name in ('public-provisioned.json', 'agent-started', 'setup-started')):
        raise ValueError('public evidence already released')
    state_path = base/'public-stream.json'
    op = request['op']
    if op == 'public-stream-begin':
        task = request['task_id']
        if task not in PUBLIC_BYTES:
            raise ValueError('unknown public task')
        state = {'task_id': task, 'total': 0, 'files': {}, 'active': None}
        with state_path.open('x') as stream:
            json.dump(state, stream)
        return {'status': 'receiving'}
    state = json.loads(state_path.read_text())
    if op == 'public-stream-file':
        if state['active'] is not None:
            raise ValueError('unfinished public file')
        name = public_name(request['name'], state['task_id'])
        size, digest = request['bytes'], request['sha256']
        if type(size) is not int or size < 0 or state['total']+size > PUBLIC_BYTES[state['task_id']]*1024**2:
            raise ValueError('public evidence byte limit')
        if type(digest) is not str or len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest):
            raise ValueError('public file digest')
        path = root/'public'/name
        parent = path.parent
        while parent != root/'public':
            if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
                raise ValueError('unsafe public parent')
            parent = parent.parent
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('xb'):
            pass
        state['active'] = {'name': name, 'bytes': size, 'sha256': digest}
        state['total'] += size
    elif op == 'public-stream-chunk':
        active = state['active']
        if active is None:
            raise ValueError('no active public file')
        encoded = request['data']
        if type(encoded) is not str or len(encoded) > 4*((CHUNK_BYTES+2)//3):
            raise ValueError('public chunk limit')
        block = base64.b64decode(encoded, validate=True)
        if len(block) > CHUNK_BYTES:
            raise ValueError('public decoded chunk limit')
        path = root/'public'/active['name']
        size = path.stat().st_size
        if type(request['offset']) is not int or request['offset'] != size or size+len(block) > active['bytes']:
            raise ValueError('public chunk offset/size')
        with path.open('ab') as stream:
            stream.write(block)
        return {'status': 'chunk_written'}
    elif op == 'public-stream-end-file':
        active = state['active']
        if active is None:
            raise ValueError('no active public file')
        path = root/'public'/active['name']
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            while block := stream.read(CHUNK_BYTES):
                digest.update(block)
        if path.stat().st_size != active['bytes'] or digest.hexdigest() != active['sha256']:
            raise ValueError('public stream hash/size mismatch')
        path.chmod(0o444)
        state['files'][active['name']] = {k: active[k] for k in ('bytes', 'sha256')}
        state['active'] = None
    elif op == 'public-stream-finish':
        if state['active'] is not None or not state['files']:
            raise ValueError('incomplete public evidence')
        digest = manifest_digest(state['files'])
        if request['inventory_sha256'] != digest:
            raise ValueError('public inventory mismatch')
        (work/'memory').mkdir(exist_ok=True)
        result = {'status': 'public_ready', 'inventory_sha256': digest,
                  'bytes': state['total'], 'files': len(state['files']),
                  'guest_root_readonly': True, 'memory_directory': '/work/memory'}
        with (base/'public-provisioned.json').open('x') as stream:
            json.dump(result, stream)
        return result
    else:
        raise ValueError('unknown public operation')
    state_path.write_text(json.dumps(state))
    return {'status': 'receiving'}
