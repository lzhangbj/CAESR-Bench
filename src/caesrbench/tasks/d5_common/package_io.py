"""Restricted file writes and legacy component entrypoints using the C2 package bound."""
from pathlib import Path
import os
import stat
import tempfile
from caesrbench.tasks.c2_common.submission import MAX_SUBMISSION_BYTES, freeze


def write_file(root, name, data):
    """Allow arbitrary package-relative bytes, never links or paths outside the package."""
    root=Path(root)
    relative=Path(name)
    if root.is_symlink() or relative.is_absolute() or not relative.parts or '..' in relative.parts:
        raise ValueError('Package-relative path required')
    path=root/relative
    for part in (path,*path.parents):
        if part==root.parent:break
        if part.is_symlink():raise ValueError('Linked package path forbidden')
    if not isinstance(data,bytes):raise ValueError('Bytes required')
    total=0
    for item in root.rglob('*'):
        mode=item.lstat().st_mode
        if stat.S_ISDIR(mode):continue
        if not stat.S_ISREG(mode) or item.stat().st_nlink!=1:raise ValueError('Linked or special package file')
        if item!=path:total+=item.stat().st_size
    if total+len(data)>MAX_SUBMISSION_BYTES:raise ValueError('Submission exceeds total byte limit')
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as stream:
        temporary=Path(stream.name)
        try:
            stream.write(data);stream.flush();os.replace(temporary,path)
        finally:temporary.unlink(missing_ok=True)
    return path


def freeze_component(source,destination):
    """New directory callers retain every helper; explicit old file callers stay compatible."""
    source=Path(source)
    policy=dict(kind='component_service',max_bytes=MAX_SUBMISSION_BYTES,
                require_summary=False,required_files=['solution.py'])
    if source.is_dir():return freeze(source,destination,**policy)
    if source.is_symlink() or not source.is_file():raise ValueError('Component package or regular solution file required')
    with tempfile.TemporaryDirectory() as directory:
        import shutil
        shutil.copyfile(source,Path(directory)/'solution.py')
        return freeze(directory,destination,**policy)
