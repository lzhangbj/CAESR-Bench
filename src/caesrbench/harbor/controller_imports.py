"""Explicit fresh-worker imports for the generic native Harbor supervisor.

The authenticated caesrbench root determines one adjacent import directory.
Task-owned numerical receipts remain separate from the caesrbench inventory.
This is trusted-controller provenance, not a sandbox or a whole-OS attestation.
Dedicated supervisors keep their own versioned entry contracts until migrated.
"""
import hashlib
import importlib.metadata
import importlib.util
import json
from pathlib import Path
import sys
import sysconfig

from .artifact_backend import controller_code_identity, _plain
from .schema import ContractError, digest

SCHEMA = 'harbor-generic-controller-imports-v1'


def registered_factory(job):
    """Locate the already authenticated row, without serializing its inventory.

    This is an exact object-origin lookup, not a substitute for registry.resolve
    or binding verification in the job and allocation authorizer.
    """
    from .harbor_integration import ArtifactJob
    from .artifact import ArtifactRegistry
    if type(job) is not ArtifactJob or type(job.registry) is not ArtifactRegistry:
        raise ContractError('Exact native artifact registry required for import provenance')
    rows = [row for row in job.registry._items.values() if row.binding is job.binding]
    if len(rows) != 1:
        raise ContractError('Unique current binding object required for import provenance')
    return rows[0]


def _factory(job):
    from .harbor_integration import ArtifactJob
    from .development_run import DevelopmentJob
    from .development_backend import D21DevelopmentFactory
    from .artifact_development_backend import ArtifactDevelopmentFactory
    from .artifact_backend import ArtifactBackendFactory
    from .d4_controller_dependencies import D4ControllerFactory
    from .c1_native_backend import C1BackendFactory
    from .d2_scoped_native import D2ScopedFactory
    from .c2_ordinary_backend import OrdinaryFactory
    from .d5_native_backend import D5Factory
    from .d62_artifact_backend import D62ArtifactFactory
    from .d65_artifact_backend import D65ArtifactFactory
    if type(job) is DevelopmentJob:
        factory = job.backend_factory
        if type(factory) not in (D21DevelopmentFactory, ArtifactDevelopmentFactory):
            raise ContractError('Development factory requires its dedicated supervisor')
        if job.scope != 'cluster_diagnostic' or factory.code_sha is None:
            raise ContractError('Native generic imports require authenticated controller code')
        return factory, factory.code_sha
    if type(job) is not ArtifactJob:
        raise ContractError('Exact generic native ArtifactJob or DevelopmentJob required')
    row = registered_factory(job)
    if row.scope != 'cluster_diagnostic':
        raise ContractError('Recording providers do not have native controller import authority')
    factory = row.backend_factory
    types = (ArtifactBackendFactory, D4ControllerFactory, C1BackendFactory, OrdinaryFactory,
             D5Factory, D62ArtifactFactory, D65ArtifactFactory, D2ScopedFactory)
    if type(factory) not in types:
        raise ContractError('Artifact factory requires its dedicated supervisor or an explicit import contract')
    expected = (factory.controller_code_sha256 if type(factory) in (ArtifactBackendFactory, D4ControllerFactory)
                else factory.controller_sha)
    if expected is None:
        raise ContractError('Native generic imports require authenticated controller code')
    return factory, expected


def _dependencies(job, factory, root):
    """Only existing exact task receipts; never search an environment for roots."""
    from .artifact_backend import ArtifactBackendFactory, C2_KIND
    from .artifact_development_backend import ArtifactDevelopmentFactory
    from .d4_controller_dependencies import D4ControllerFactory
    result = []
    if type(factory) is D4ControllerFactory:
        result.append(factory.controller_numerics)
    if type(factory) is ArtifactBackendFactory and factory.runtime.kind == C2_KIND:
        # The old standalone generic C2 factory did not bind an adjacent
        # numerical receipt. Do not silently create one or search host packages.
        raise ContractError('Legacy standalone C2 requires an explicit controller dependency contract')
    elif type(factory) is ArtifactDevelopmentFactory:
        from .artifact_development_recipe import LEGACY_C2_TASKS
        if job.binding.task_id in LEGACY_C2_TASKS:
            runtime=factory.runtime
            runtime.manifest.verify(runtime.root)
            value=json.loads((runtime.root/runtime.manifest.path).read_bytes())
            receipt=value['legacy_dependencies']['controller_numerics']
            result.append(receipt)
    for receipt in result:
        _numerical_origin(receipt, job.binding.task_id, root)
        if _plain(receipt['root']) != root.parent:
            raise ContractError('Undeclared external controller dependency root')
    return result


def _numerical_origin(receipt, task, root):
    from .c2_controller_dependencies import SCHEMA as NUMERICS_SCHEMA, MANIFEST, VERSIONS, _check_loaded
    if (receipt.get('schema') != NUMERICS_SCHEMA or receipt.get('task_id') != task
            or receipt.get('runtime_manifest_sha256') != MANIFEST or receipt.get('versions') != VERSIONS
            or _plain(receipt['root']) != root.parent):
        raise ContractError('Declared original numerical dependency identity changed')
    _check_loaded(root.parent)
    for name,version in VERSIONS.items():
        spec=importlib.util.find_spec(name)
        if spec is None or spec.origin is None or _plain(spec.origin)!=root.parent/name/'__init__.py':
            raise ContractError('Declared numerical dependency resolves outside the fixed installation')
        loaded=sys.modules.get(name)
        if loaded is not None and loaded.__version__!=version:
            raise ContractError('Loaded numerical dependency version changed')


def _loaded_caesrbench(root):
    for name, module in tuple(sys.modules.items()):
        if name != 'caesrbench' and not name.startswith('caesrbench.'):
            continue
        path = getattr(module, '__file__', None)
        if path is not None and not _plain(path).is_relative_to(root):
            raise ContractError('Foreign loaded caesrbench module cannot enter the native worker')


def _interpreter():
    if sys.implementation.name != 'cpython' or sys.version_info[:2] != (3, 12):
        raise ContractError('Native Harbor worker requires the declared CPython 3.12 interpreter')
    binary = Path(sys.executable).resolve(strict=True)
    # This pins the interpreter executable, not every shared library/OS file.
    return dict(executable=str(binary), sha256=hashlib.sha256(binary.read_bytes()).hexdigest(),
                prefix=str(Path(sys.prefix).resolve()), version=list(sys.version_info[:3]),
                cache_tag=sys.implementation.cache_tag, whole_interpreter_closure_attested=False)


def _harbor():
    distribution = importlib.metadata.distribution('harbor')
    if distribution.version != '0.25.0':
        raise ContractError('Exact Harbor 0.25.0 controller dependency required')
    root = _plain(distribution.locate_file('harbor'))
    expected = Path(sys.prefix).resolve()/'lib'/f'python{sys.version_info.major}.{sys.version_info.minor}'/'site-packages'/'harbor'
    if root != expected:
        raise ContractError('Harbor must originate in the explicit interpreter installation')
    initializer=_plain(root/'__init__.py')
    if not initializer.is_file():
        raise ContractError('Incomplete Harbor controller dependency')
    for name, module in tuple(sys.modules.items()):
        if name == 'harbor' or name.startswith('harbor.'):
            path = getattr(module, '__file__', None)
            if path is not None and not _plain(path).is_relative_to(root):
                raise ContractError('Foreign loaded Harbor package')
    return dict(version=distribution.version, root=str(root),
                initializer_sha256=hashlib.sha256(initializer.read_bytes()).hexdigest(),
                distribution_metadata_sha256=hashlib.sha256(distribution.read_text('METADATA').encode()).hexdigest(),
                whole_harbor_package_attested=False, transitive_site_packages_attested=False)


def _import_binding(job, *, startup):
    """Import proof only: never recursively recheck the job/runtime/corpus.

    load_job and the existing allocation authorizer retain their original full
    checks. Startup verifies the code snapshot; live proof rebinds its exact
    typed digest/root and module origins without caching or re-running that job.
    """
    factory, expected = _factory(job)
    root = _plain(Path(__file__).parent.parent)
    if startup:
        code = controller_code_identity()
        if _plain(code['root']) != root or digest(code) != expected:
            raise ContractError('Native child installation differs from admitted controller code')
    _loaded_caesrbench(root)
    dependencies = _dependencies(job, factory, root)
    return dict(schema=SCHEMA, factory_type=type(factory).__module__+'.'+type(factory).__name__,
        controller_root=str(root), controller_code_sha256=expected,
        pythonpath=[str(root.parent)], task_dependencies=dependencies,
        interpreter=_interpreter(), harbor=_harbor(),
        ambient_pythonpath_used=False, current_directory_imported=False)


def startup_identity(job):
    """Verify the complete declared controller snapshot once at worker startup.

    This records observed startup bytes; it is not evidence that those bytes
    stay unchanged later. Existing task-owned live verification remains active.
    """
    return _import_binding(job, startup=True)


def live_import_binding(job):
    """Rebind live module origins and explicit spec, without rechecking a job.

    No previous gate success is cached or reused. This supplementary origin
    check does not replace the task factory's current code/dependency checks.
    Harbor initializer/metadata and interpreter executable are small explicit
    identities, not a recursive Harbor/site-packages byte inventory.
    """
    return _import_binding(job, startup=False)


# Initial public entry name retained while callers use the explicit phase name.
identity = startup_identity


def environment(value):
    if (type(value) is not dict or value.get('schema') != SCHEMA
            or type(value.get('pythonpath')) is not list or len(value['pythonpath']) != 1
            or value['pythonpath'] != [str(_plain(value['controller_root']).parent)]
            or value.get('ambient_pythonpath_used') is not False
            or value.get('current_directory_imported') is not False):
        raise ContractError('Exact nonempty native worker import identity required')
    return dict(PYTHONPATH=value['pythonpath'][0], PYTHONDONTWRITEBYTECODE='1')


def _worker_search_path(expected):
    """Reject roots injected after startup by .pth/sitecustomize or a caller."""
    stdlib = Path(sysconfig.get_path('stdlib')).absolute()
    platform_stdlib = Path(sysconfig.get_path('platstdlib')).absolute()
    roots = {str(stdlib), str(platform_stdlib),
             str(Path(sys.base_prefix)/'lib'/f'python{sys.version_info.major}{sys.version_info.minor}.zip'),
             str(stdlib/'lib-dynload'), str(platform_stdlib/'lib-dynload'),
             str(Path(expected['harbor']['root']).parent), *expected['pythonpath']}
    if any(not isinstance(p,str) or not p or str(Path(p).absolute()) not in roots for p in sys.path):
        raise ContractError('Native worker contains an undeclared import search root')


def verify(job, expected, *, worker=False, startup=False):
    observed = startup_identity(job) if startup else live_import_binding(job)
    if expected is None or observed != expected:
        raise ContractError('Native worker import identity changed or is absent')
    env = environment(expected)
    if worker:
        import os
        if not sys.flags.safe_path or any(os.environ.get(k) != v for k, v in env.items()):
            raise ContractError('Native worker did not use the exact safe import environment')
        _worker_search_path(expected)
        if not expected['task_dependencies'] and any(
                n == package or n.startswith(package+'.')
                for n in sys.modules for package in ('numpy','scipy')):
            raise ContractError('Loaded numerical package has no declared native controller receipt')
    return expected
