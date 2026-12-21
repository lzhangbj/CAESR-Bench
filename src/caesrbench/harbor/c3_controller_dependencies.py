"""Original native C3 controller NumPy/SciPy closure, never a host fallback.

The inherited opaque runtime receipt validator imports D4.1's state module,
which imports SciPy. Preserve those original imports and numerical bytes rather
than silently relying on whichever scientific environment runs the controller.
"""
from __future__ import annotations

import ast
import hashlib
import importlib
import json
from pathlib import Path
import sys
import time

from .schema import ContractError,canonical_bytes,digest
from .c3_runtime import _root

PREFIX='payload/base_runtime/opt/python/lib/python3.12/site-packages/'
PACKAGES=('numpy','numpy.libs','scipy','scipy.libs')
RECEIPT='c3-controller-dependencies.json'
SCHEMA='harbor-c3-controller-dependencies-v1'


def selected_dependencies(runtime):
    value=runtime.verify(full=False)
    files={name.removeprefix(PREFIX):row for name,row in value['files'].items()
        if any(name.startswith(PREFIX+package+'/') for package in PACKAGES)}
    if any(not any(name.startswith(package+'/') for name in files) for package in PACKAGES):
        raise ContractError('Original controller NumPy/SciPy packages and native libraries required')
    return files


def _version(path):
    tree=ast.parse(path.read_text());values=[]
    for node in tree.body:
        if (isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='version' for t in node.targets)
                and isinstance(node.value,ast.Constant) and isinstance(node.value.value,str)):
            values.append(node.value.value)
    if len(values)!=1:raise ContractError('Exact original generated package version required')
    return values[0]


def install_controller_dependencies(runtime,destination):
    """Independently copy a bounded original closure into a new controller root.

    An existing root may contain controller code; these dependency namespaces
    and the receipt must all be absent. No install/fetch/import is performed.
    """
    root=_root(destination);root.mkdir(parents=True,exist_ok=True)
    if any((root/name).exists() or (root/name).is_symlink() for name in (*PACKAGES,RECEIPT)):
        raise ContractError('Preserve existing controller dependency installations')
    files=selected_dependencies(runtime);source=_root(runtime.directory)/PREFIX
    if len(files)>10000 or sum(r['bytes'] for r in files.values())>512*1024**2:
        raise ContractError('Original controller dependency copy exceeds finite protection')
    end=time.monotonic()+180
    for name,row in sorted(files.items()):
        if time.monotonic()>=end:raise TimeoutError('Original controller dependency copy deadline')
        original=_root(source/name);raw=original.read_bytes()
        if len(raw)!=row['bytes'] or hashlib.sha256(raw).hexdigest()!=row['sha256']:
            raise ContractError('Original controller dependency bytes changed')
        target=root/name;target.parent.mkdir(parents=True,exist_ok=True)
        with target.open('xb') as stream:stream.write(raw)
        target.chmod(0o444|row['executable_bits'])
    versions={name:_version(root/name/'version.py') for name in ('numpy','scipy')}
    receipt=dict(schema=SCHEMA,source_runtime_manifest_sha256=runtime.manifest_sha256,
        versions=versions,files=files,independent_copy=True)
    (root/RECEIPT).write_bytes(canonical_bytes(receipt)+b'\n');(root/RECEIPT).chmod(0o444)
    return receipt


def controller_dependency_identity(runtime):
    """Verify installed and already-loaded dependencies before any native POST."""
    root=_root(Path(__file__).resolve().parents[2]);receipt_path=root/RECEIPT
    try:receipt=json.loads(receipt_path.read_bytes())
    except (OSError,ValueError) as exc:raise ContractError('Pinned C3 controller dependencies are not installed') from exc
    files=selected_dependencies(runtime)
    if (set(receipt)!={'schema','source_runtime_manifest_sha256','versions','files','independent_copy'}
            or receipt['schema']!=SCHEMA or receipt['files']!=files or receipt['independent_copy'] is not True):
        raise ContractError('Controller dependency receipt differs from original runtime')
    from .verification import shared_static_result
    shared_static_result('shared.c3-numerical-files-v1', [str(root), digest(files)],
                         lambda: _verify_files(root, files))
    # Inspect preloaded modules before importing: never accept foreign modules
    # merely because their version strings happen to match the original build.
    def check_loaded():
        for name,module in tuple(sys.modules.items()):
            if not any(name==package or name.startswith(package+'.') for package in ('numpy','scipy')):continue
            path=getattr(module,'__file__',None)
            if path is not None and not _root(path).is_relative_to(root/name.split('.')[0]):
                raise ContractError('Foreign preloaded controller numerical module: '+name)
    check_loaded()
    versions={name:_version(root/name/'version.py') for name in ('numpy','scipy')}
    if versions!=receipt['versions']:raise ContractError('Original controller package versions changed')
    for name in ('numpy','scipy'):
        module=importlib.import_module(name)
        if _root(module.__file__)!=root/name/'__init__.py' or module.__version__!=versions[name]:
            raise ContractError('Controller dependency resolved outside the fixed installation')
    check_loaded()
    return dict(schema=SCHEMA,root=str(root),receipt_sha256=hashlib.sha256(receipt_path.read_bytes()).hexdigest(),
        versions=versions,files_sha256=digest(files),file_count=len(files),bytes=sum(r['bytes'] for r in files.values()))


def _verify_files(root, files):
    observed={}
    for package in PACKAGES:
        folder=_root(root/package)
        if not folder.is_dir():raise ContractError('Original controller dependency namespace missing')
        for path in folder.rglob('*'):
            _root(path)
            if path.is_dir():continue
            if not path.is_file() or path.stat().st_nlink!=1:
                raise ContractError('Controller dependency must be an independent regular file')
            name=path.relative_to(root).as_posix();raw=path.read_bytes();row=files.get(name)
            if (row is None or len(raw)!=row['bytes'] or path.stat().st_mode&0o111!=row['executable_bits']
                    or hashlib.sha256(raw).hexdigest()!=row['sha256']):
                raise ContractError('Controller numerical dependency bytes changed: '+name)
            observed[name]=row
    if observed!=files:raise ContractError('Incomplete original controller numerical closure')
