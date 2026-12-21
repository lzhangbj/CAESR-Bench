"""Exact original D5.2 numerical closure in a dedicated one-Job controller."""
from contextlib import contextmanager
import hashlib
import importlib
import importlib.machinery
import importlib.util
from pathlib import Path
import shutil
import sys
import sysconfig
import types

from .artifact_backend import _plain
from .schema import ContractError,FileIdentity,digest

SITE_PREFIX='opt/python/lib/python3.12/site-packages/'
DEPENDENCIES=('numpy','numpy.libs','scipy','scipy.libs')
VERSIONS=(('numpy','1.26.4'),('scipy','1.13.1'))
METRIC='scripts/d5_2/metric.py'
SUPPORT='src/caesrbench/tasks/c2_common/evaluation_support.py'


def numerical_inventory(runtime):
    manifest=runtime.verify(full=False)
    files={p.removeprefix(SITE_PREFIX):sha for p,sha in manifest['files'].items()
        if p.startswith(tuple(SITE_PREFIX+name+'/' for name in DEPENDENCIES))}
    if any(name+'/__init__.py' not in files or not any(p.startswith(name+'.libs/') for p in files) for name,_ in VERSIONS):
        raise ContractError('Complete original NumPy/SciPy module/library inventories required')
    return files


def install_controller_numerics(runtime,destination):
    """Explicit fresh controller dependency copy; never modify a shared environment."""
    root=_plain(destination);files=numerical_inventory(runtime)
    if any((root/name).exists() or (root/name).is_symlink() for name in DEPENDENCIES):
        raise ContractError('Controller numerical dependency destination must be fresh')
    for name,sha in files.items():
        original=FileIdentity(SITE_PREFIX+name,sha);original.verify(runtime.root)
        target=root/name;target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(runtime.root/original.path,target);target.chmod(0o444|(target.stat().st_mode&0o111))
        FileIdentity(name,sha).verify(root);original.verify(runtime.root)
    return dict(root=str(root),files_sha256=digest(files),files=len(files),bytes=sum((root/p).stat().st_size for p in files))


def verify_controller_numerics(runtime):
    root=_plain(Path(__file__).parents[2]);files=numerical_inventory(runtime)
    if sys.version_info[:2]!=(3,12):raise ContractError('D5.2 original controller NumPy requires CPython 3.12 ABI')
    expected={name:root/name/'__init__.py' for name,_ in VERSIONS}
    for name,path in expected.items():
        spec=importlib.util.find_spec(name)
        if spec is None or spec.origin is None or _plain(spec.origin)!=path:
            raise ContractError('D5.2 numerical dependencies must resolve from the exact adjacent controller installation')
    for name,module in tuple(sys.modules.items()):
        package=next((p for p,_ in VERSIONS if name==p or name.startswith(p+'.')),None)
        if package:
            origin=getattr(module,'__file__',None)
            if origin is not None and not _plain(origin).is_relative_to(root/package):
                raise ContractError('Foreign preloaded numerical module cannot enter the D5.2 controller')
    from .verification import shared_static_result
    shared_static_result('shared.d52-numerical-files-v1', [str(root), digest(files)],
                         lambda: _verify_files(root, files))
    # Source and native-library bytes are checked before executing the package.
    for name,version in VERSIONS:
        module=importlib.import_module(name)
        if module.__version__!=version or _plain(module.__file__)!=expected[name]:
            raise ContractError('Original NumPy1.26.4/SciPy1.13.1 controller dependencies required')
    return dict(schema='harbor-d52-controller-numerics-v2',root=str(root),versions=dict(VERSIONS),
        files_sha256=digest(files),files=len(files),runtime_manifest_sha256=runtime.manifest.sha256,
        interpreter=dict(implementation=sys.implementation.name,version=list(sys.version_info[:3]),
            cache_tag=sys.implementation.cache_tag,soabi=sysconfig.get_config_var('SOABI')))



@contextmanager
def pinned_metric(binding,root):
    """Load only fixed original metric bytes; restore all scripts modules on exit.

    Native workers own one Job. Preloaded scripts namespaces are refused rather
    than trusting an ambient checkout, candidate package or previous operation.
    No sys.path entry or persistent module-verification cache is added.
    """
    root=_plain(root);identities={f.path:f for f in binding.private_files}
    if METRIC not in identities or SUPPORT not in identities:raise ContractError('Original metric dependencies must be bound')
    identities[METRIC].verify(root);identities[SUPPORT].verify(root)
    support=importlib.util.find_spec('caesrbench.tasks.c2_common.evaluation_support')
    if (support is None or support.origin is None
            or _plain(support.origin)!=Path(__file__).parents[1]/'tasks/c2_common/evaluation_support.py'):
        raise ContractError('Original installed controller evaluation support missing')
    FileIdentity(Path(support.origin).name,identities[SUPPORT].sha256).verify(_plain(support.origin).parent)
    previous={name:module for name,module in sys.modules.items() if name=='scripts' or name.startswith('scripts.')}
    if previous:raise ContractError('Preloaded scripts namespace collides with the exact D5.2 metric operation')
    raw=(root/METRIC).read_bytes()
    if hashlib.sha256(raw).hexdigest()!=identities[METRIC].sha256:raise ContractError('Original metric changed before import')
    try:
        for name in ('scripts','scripts.d5_2'):
            module=types.ModuleType(name);module.__path__=[]
            module.__spec__=importlib.machinery.ModuleSpec(name,loader=None,is_package=True)
            sys.modules[name]=module
        module=types.ModuleType('scripts.d5_2.metric');module.__file__=str(root/METRIC);module.__package__='scripts.d5_2'
        module.__spec__=importlib.util.spec_from_file_location(module.__name__,root/METRIC)
        sys.modules[module.__name__]=module
        exec(compile(raw,str(root/METRIC),'exec'),module.__dict__)
        sys.modules['scripts'].d5_2=sys.modules['scripts.d5_2'];sys.modules['scripts.d5_2'].metric=module
        identities[METRIC].verify(root);identities[SUPPORT].verify(root)
        yield module
        identities[METRIC].verify(root);identities[SUPPORT].verify(root)
    finally:
        for name in tuple(sys.modules):
            if name=='scripts' or name.startswith('scripts.'):sys.modules.pop(name,None)
        sys.modules.update(previous)


def _verify_files(root, files):
    actual=set()
    for name in DEPENDENCIES:
        directory=_plain(root/name)
        if not directory.is_dir():raise ContractError('D5.2 controller numerical dependency is incomplete')
        for p in directory.rglob('*'):
            if p.is_symlink():raise ContractError('Linked D5.2 controller numerical member')
            if p.is_file():actual.add(p.relative_to(root).as_posix())
            elif not p.is_dir():raise ContractError('Nonregular D5.2 controller numerical member')
    if actual!=set(files):raise ContractError('D5.2 controller numerical inventory differs from original runtime')
    for name,sha in files.items():FileIdentity(name,sha).verify(root)
