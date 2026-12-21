"""Immutable submission snapshots and a declared serial/shared resource profile."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import uuid
from .errors import InfrastructureError
from caesrbench.tasks.c2_common.submission import MAX_SUBMISSION_BYTES


def file_hash(path):
    digest=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''):digest.update(chunk)
    return digest.hexdigest()


def inventory(root, *, max_bytes=MAX_SUBMISSION_BYTES, max_files=None):
    root=Path(root)
    if root.is_symlink() or not root.is_dir():raise ValueError('Expected regular submission directory')
    # File counts and extensions are not submission-capacity policies.
    files={};size=0
    total=sum(p.lstat().st_size for p in root.rglob('*') if not stat.S_ISDIR(p.lstat().st_mode))
    if total>MAX_SUBMISSION_BYTES:raise ValueError('Submission exceeds total package byte limit')
    for path in sorted(root.rglob('*')):
        mode=path.lstat().st_mode
        if stat.S_ISDIR(mode):continue
        if not stat.S_ISREG(mode) or path.stat().st_nlink!=1:raise ValueError('Only regular submission files are allowed')
        size+=path.stat().st_size
        if size>MAX_SUBMISSION_BYTES:
            raise ValueError('Submission exceeds total package byte limit')
        files[str(path.relative_to(root))]=file_hash(path)
    if not files:raise ValueError('Empty submission')
    return files


def snapshot_submission(source,destination,*,expected=None,deadline=None):
    source=Path(source);destination=Path(destination)
    if deadline:deadline.check()
    before=inventory(source)
    if expected is not None and before!=expected:raise ValueError('Accepted submission identity mismatch')
    if deadline:deadline.check()
    temporary=destination.with_name(destination.name+'.freezing-'+uuid.uuid4().hex)
    try:
        shutil.copytree(source,temporary)
        if deadline:deadline.check()
        if inventory(temporary)!=before or inventory(source)!=before:
            raise ValueError('Submission changed while freezing')
        if deadline:deadline.check()
        if destination.exists():raise FileExistsError(destination)
        temporary.rename(destination)
    except BaseException:
        shutil.rmtree(temporary,ignore_errors=True)
        raise

    return before


def check_snapshot(snapshot,manifest):
    if inventory(snapshot)!=manifest:raise InfrastructureError('Evaluation snapshot changed')


def attempt_directory(parent,case):
    path=Path(parent)/('attempt-'+uuid.uuid4().hex)/case
    path.mkdir(parents=True,exist_ok=False)
    return path


def resource_profile(workers=1):
    if workers!=1:raise ValueError('D6 local evaluation uses one serial case; CPU affinity is shared, not exclusive')
    return dict(workers=1,cpu_affinity=sorted(os.sched_getaffinity(0))[:16],
                allocation='serial cases, shared host CPU affinity; no exclusive-node claim',
                aggregate_rss_limit_bytes=16*1024**3,workspace_limit_bytes=8*1024**3,
                submission_limit_bytes=MAX_SUBMISSION_BYTES,total_storage_capacity_bytes=13*1024**3,
                workspace_excludes_submission=True)


def workspace_limit_reason(work):
    """Submission gets one 5 GiB total; scratch retains its independent limits."""
    root=Path(work);scratch_bytes=package_bytes=scratch_entries=0
    for path in root.rglob('*'):
        rel=path.relative_to(root)
        try:
            metadata=path.lstat()
        except FileNotFoundError:
            # Live numerical libraries can delete temporary files after the
            # directory scan. Disappeared entries consume no current storage.
            continue
        mode=metadata.st_mode
        if rel.parts[0]=='submission':
            if stat.S_ISREG(mode):package_bytes+=metadata.st_size
            if package_bytes>MAX_SUBMISSION_BYTES:return 'submission total byte limit'
            continue
        scratch_entries+=1
        if stat.S_ISREG(mode):
            size=metadata.st_size;scratch_bytes+=size
            if size>1024**3:return 'scratch per-file limit'
        if scratch_entries>20000 or scratch_bytes>8*1024**3:return 'scratch workspace limit'
    return None


def write(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,indent=2,allow_nan=False)+'\n')
