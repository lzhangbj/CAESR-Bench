"""Trusted cross-volume input publication for the exact D6 CPU workers."""
import hashlib
import json
from pathlib import Path
import shutil
import stat


def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024**2), b''):
            h.update(block)
    return h.hexdigest()


def inventory(root):
    root = Path(root)
    if not root.is_dir() or any(p.is_symlink() for p in (root,*root.parents)):
        raise ValueError('Exact unlinked immutable input directory required')
    files = {}
    for p in root.rglob('*'):
        info = p.lstat()
        if stat.S_ISDIR(info.st_mode):
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError('Immutable input contains nonregular or multiply linked bytes')
        files[str(p.relative_to(root))] = sha(p)
    return files


def move_verified(source, destination, expected):
    """Copy/hash then remove staging; rename is not valid across emptyDirs."""
    source, destination = Path(source), Path(destination)
    if type(expected) is not dict or inventory(source) != expected:
        raise ValueError('Immutable staging inventory changed')
    if destination.exists() or any(p.is_symlink() for p in (destination,*destination.parents)):
        raise ValueError('Fresh immutable input destination required')
    destination.mkdir(parents=True, exist_ok=False)
    copied = 0
    try:
        for name, expected_sha in sorted(expected.items()):
            if not name or Path(name).is_absolute() or '..' in Path(name).parts:
                raise ValueError('Invalid immutable relative member')
            src, out = source/name, destination/name
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, out);out.chmod(0o444 | (src.stat().st_mode & 0o111))
            if sha(out) != expected_sha:
                raise ValueError('Cross-volume immutable input copy changed')
            copied += out.stat().st_size
        if inventory(source) != expected or inventory(destination) != expected:
            raise ValueError('Immutable input changed during publication')
    except BaseException:
        shutil.rmtree(destination)
        raise
    shutil.rmtree(source)
    return dict(method='verified_cross_volume_copy', files=len(expected), bytes=copied,
                source_staging_removed=True)


def supplement(source, expected, probe, *, runtime=Path('/runtime')):
    """Publish only the runtime descriptor's explicit additional immutable files."""
    source = Path(source)
    if inventory(source) != expected or expected.get(probe['path']) != probe['sha256']:
        raise ValueError('CPU supplement or probe identity differs')
    result = {}
    for name, expected_sha in expected.items():
        if name == probe['path']:
            target = runtime/'probe/check.py'
        elif name.startswith('rootfs/'):
            target = runtime/name
        elif name.startswith('helpers/'):
            target = runtime/'d65-helper'/name.removeprefix('helpers/')
        else:
            raise ValueError('Unregistered CPU supplement member')
        if any(p.is_symlink() for p in (target,*target.parents)):
            raise ValueError('Linked supplement target')
        target.parent.mkdir(parents=True,exist_ok=True)
        if target.exists():
            if not target.is_file() or sha(target) != expected_sha:
                raise ValueError('CPU supplemental dependency conflicts with sealed runtime')
        else:
            shutil.copyfile(source/name,target);target.chmod((source/name).stat().st_mode&0o777)
        if sha(target) != expected_sha:
            raise ValueError('CPU supplemental copy drift')
        result[name] = expected_sha
    if inventory(source) != expected:
        raise ValueError('CPU supplemental source changed')
    shutil.rmtree(source)
    return dict(files=result, staging_removed=True, host_os_fallback=False)


def publish(config, files, *, base=Path('/workspace/session'), runtime=Path('/runtime')):
    from caesrbench.runtime.execution_profiles import ExecutionProfile
    from caesrbench.harbor.c2_cpu_worker import validate_config, RESOURCE_SCHEMA
    from caesrbench.harbor.d62_native_worker import audit, usage
    profile = ExecutionProfile.from_dict(json.loads((base/'profile.json').read_text()))
    validate_config(config, profile)
    before = dict(workspace=usage('/workspace'), runtime=usage(runtime))
    if (max(before['workspace']['apparent_bytes'],before['workspace']['allocated_bytes']) > profile.workspace_mib*1024**2
            or max(before['runtime']['apparent_bytes'],before['runtime']['allocated_bytes']) > profile.runtime_storage_mib*1024**2):
        raise ValueError('CPU setup storage exceeds explicit engineering allocation')
    # The largest judge capture remains in its 64 GiB workspace. Execution's
    # immutable accepted/public inputs move to runtime before its 8 GiB scratch.
    workspace_inputs = config['stage_id'] == 'judge' or config['schema'] == RESOURCE_SCHEMA
    destination = base/'inputs' if workspace_inputs else runtime/'inputs'
    installation = move_verified(base/'work/input-staging', destination, files)
    rootfs = runtime/'rootfs'
    for target, source in config['mounts'].items():
        source = Path(source)
        if source == Path('/runtime/controller') or source == Path('/runtime/d65-helper'):
            if not source.is_dir():
                raise ValueError('Task-owned trusted helper closure missing')
        else:
            if not source.is_relative_to(destination):
                raise ValueError('Stage immutable input volume differs from bound config')
            source.mkdir(parents=True, exist_ok=True)
        (rootfs/target.lstrip('/')).mkdir(parents=True, exist_ok=True)
    for name in ('work', 'tmp', 'proc', 'probe'):
        (rootfs/name).mkdir(parents=True, exist_ok=True)
    for name in ('submission', 'memory', 'logs'):
        (base/'work'/name).mkdir(exist_ok=True)
    if config['stage_id'] != 'development':
        (base/'work/output').mkdir(exist_ok=False)
    with (base/'cpu-stage.json').open('x') as out:
        json.dump(config,out)
    report = audit(profile, report_only=True)
    return dict(report, setup_storage_before_publication=before,
                immutable_publication=installation, input_storage='workspace' if workspace_inputs else 'runtime',
                scratch_storage='workspace', hard_disk_quota=False,
                maximum_legal_candidate_capacity_proven=False)
