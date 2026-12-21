"""Standalone package checking/freezing shared with public development tools."""
import ast
import hashlib
import json
from pathlib import Path
import shutil
import stat

MAX_SUBMISSION_BYTES = 5 * 1024**3


def object_record(path):
    """Malformed learner JSON is a repairable rejection, not a controller error."""
    try:
        record = json.loads(Path(path).read_text())
    except (ValueError, UnicodeError, FileNotFoundError, PermissionError, IsADirectoryError, RecursionError) as exc:
        raise ValueError('Cannot read submission JSON: ' + Path(path).name) from exc
    if not isinstance(record, dict):
        raise ValueError('Submission JSON must be an object: ' + Path(path).name)
    return record


def inventory(root):
    root=Path(root)
    if root.is_symlink() or not root.is_dir():raise ValueError('Submission must be a regular directory')
    result={}
    for p in sorted(root.rglob('*')):
        mode=p.lstat().st_mode
        if stat.S_ISDIR(mode):continue
        if not stat.S_ISREG(mode) or p.stat().st_nlink!=1:raise ValueError('Linked or special submission file: '+str(p))
        h=hashlib.sha256()
        with p.open('rb') as f:
            for block in iter(lambda:f.read(1024**2),b''):h.update(block)
        result[str(p.relative_to(root))]=h.hexdigest()
    return result


def check(root, *, max_bytes=MAX_SUBMISSION_BYTES, max_files=None, kind='command', schema_version=None,
          required_files=None, allowed_suffixes=None, require_summary=True):
    root=Path(root)
    # Bound work before hashing potentially large, untrusted files.
    paths=[p for p in root.rglob('*') if not stat.S_ISDIR(p.lstat().st_mode)]
    size=sum(p.lstat().st_size for p in paths)
    # Legacy keyword arguments remain readable, but new controllers have one
    # package policy. Protocol and runtime limits are independent of this cap.
    if size>MAX_SUBMISSION_BYTES:raise ValueError('Submission exceeds 5 GiB unfolded byte limit')
    files=inventory(root)
    if require_summary and 'summary.md' not in files:raise ValueError('Missing summary.md')
    if required_files and not set(required_files)<=set(files):raise ValueError('Missing required submission files')
    if kind in ('cuda_plugin','fluid_contact_plugin','component_service','python_callback'):
        command={'cuda_plugin':['contact.cu'],'fluid_contact_plugin':['fluid.py','contact.cpp'],
                 'component_service':['solution.py'], 'python_callback':list(required_files or [])}[kind]
        if not set(command)<=set(files):raise ValueError('Missing entrypoint')
        if kind=='cuda_plugin':
            import math
            params=object_record(root/'params.json');mu=params.get('friction')
            if type(mu) not in (int,float) or not math.isfinite(mu) or mu<0 or params.get('state') not in ('stateless','stateful'):
                raise ValueError('Invalid friction/state params')
        for name in command:
            if name.endswith('.py'):
                try:ast.parse((root/name).read_text(),filename=name)
                except (SyntaxError,UnicodeError,RecursionError) as exc:raise ValueError('Invalid Python source') from exc
        return dict(files=files,command=command,bytes=size)

    if kind=='python_batch':
        if 'main.py' not in files:raise ValueError('Missing main.py')
        if 'submission.json' not in files or (root/'submission.json').stat().st_size>65536:raise ValueError('Missing or oversized submission.json')
        record=object_record(root/'submission.json')
        command=['/opt/python/bin/python','/submission/main.py']
        if record!=dict(schema_version='1.0',command=command):raise ValueError('Invalid main.py submission manifest')
        if not (root/'summary.md').read_text().strip():raise ValueError('Nonempty summary.md required')
        code=[root/'main.py']
        for p in code:
            try:ast.parse(p.read_text(),filename=str(p))
            except (SyntaxError,UnicodeError,RecursionError) as exc:raise ValueError('Invalid Python source: '+str(exc)) from exc
    else:
        if 'submission.json' not in files or (root/'submission.json').stat().st_size>65536:raise ValueError('Missing or oversized submission.json')
        record=object_record(root/'submission.json')
        if schema_version is not None and record.get('schema_version')!=schema_version:raise ValueError('Invalid submission schema_version')
        command=record.get('command')
        if (not isinstance(command,list) or not command or len(command)>128 or
            any(not isinstance(s,str) or not s or '\0' in s for s in command) or sum(map(len,command))>65536):raise ValueError('Invalid argv command')
    return dict(files=files,command=command,bytes=size)


def freeze(root, destination, **policy):
    """Freeze exactly checked bytes; never accept a source changed during copying."""
    before=check(root,**policy);destination=Path(destination)
    if destination.exists():raise FileExistsError('Freeze destination already exists')
    shutil.copytree(root,destination)
    try:
        if check(root,**policy)!=before or check(destination,**policy)!=before:
            raise ValueError('Submission changed during freeze')
    except BaseException:
        shutil.rmtree(destination)
        raise
    return before


def describe(contract, receipt):
    """Versioned metadata outside the existing task-specific submission ABI."""
    return dict(schema='c2-submission-description-1',task_id=contract['task_id'],
        task_version=contract['task_version'],interface_version=contract['schema'],
        submission_kind=contract['interface_profile'],entrypoint=receipt['command'],
        dependency_files=receipt['files'],bytes=receipt['bytes'],
        output_schema=contract['output_schema'])
