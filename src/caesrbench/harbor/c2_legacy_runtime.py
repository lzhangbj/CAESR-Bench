"""Explicit offline dependencies for original D4.1/D4.2 C2 development."""
from pathlib import Path
import shutil

from .artifact_backend import C2_KIND, RuntimeBundle, _plain
from .c2_controller_dependencies import MANIFEST, verify_controller_numerics
from .schema import ContractError, FileIdentity

TASKS = ('D4.1', 'D4.2')
SCHEMA = 'harbor-d41-d42-original-runtime-closure-v1'


def prepare_shared_runtime(release, destination):
    source = (_plain(release)/'assets/runtimes/shared-cpu').resolve(strict=True)
    runtime = RuntimeBundle(source, FileIdentity('runtime_manifest.json', MANIFEST), C2_KIND)
    runtime.verify()
    root = _plain(destination)
    if root.exists():
        raise ContractError('Original C2 runtime destination must be fresh')
    shutil.copytree(source, root)
    result = RuntimeBundle(root, runtime.manifest, runtime.kind)
    result.verify()
    return result


def prepare_dependencies(base, task, *, pillow_wheel, scoring_site_packages, destination):
    if task not in TASKS:
        raise ContractError('Exact D4.1/D4.2 dependency owner required')
    numerics = verify_controller_numerics(base, task_id=task)
    from .c2_development_dependencies import prepare
    from .scoring_dependencies import install_scoring_dependencies
    root = _plain(destination);root.mkdir(parents=True, exist_ok=False)
    public = prepare(wheel=pillow_wheel, destination=root/'public-tools')
    scorer = install_scoring_dependencies(scoring_site_packages, root/'scorer')
    return dict(schema=SCHEMA, task_id=task, controller_numerics=numerics,
                public_tools=public.identity, scorer=scorer.identity)


def dependency_objects(value):
    from .c2_development_dependencies import PinnedDevelopmentDependencies
    from .scoring_dependencies import PinnedScoringDependencies
    public, scorer = value['public_tools'], value['scorer']
    return (PinnedDevelopmentDependencies(Path(public['directory']), public['receipt_sha256']),
            PinnedScoringDependencies(Path(scorer['root']), scorer['receipt_sha256']))


def verify_dependencies(value, base, task):
    if (task not in TASKS or not isinstance(value, dict)
            or set(value) != {'schema', 'task_id', 'controller_numerics', 'public_tools', 'scorer'}
            or value['schema'] != SCHEMA or value['task_id'] != task):
        raise ContractError('Exact original C2 development dependency closure required')
    numerics = verify_controller_numerics(base, task_id=task)
    public, scorer = dependency_objects(value)
    if (value['controller_numerics'] != numerics or value['public_tools'] != public.identity
            or value['scorer'] != scorer.identity):
        raise ContractError('Original C2 dependency closure changed after binding')
    return public, scorer


def capacity(base, value, *, task, public_bytes=0, input_bytes=0, workspace_bytes, runtime_bytes):
    """Measured fixed input/dependency preflight, never a new candidate limit."""
    public, scorer = verify_dependencies(value, base, task)
    m = base.verify(full=False)
    allocation = lambda p: max(4096, ((p.stat().st_size+4095)//4096)*4096)
    from .verification import published_directory_usage
    def usage(directory):
        recorded = published_directory_usage(directory)
        if recorded is not None:
            return recorded
        paths = list(directory.rglob('*'))
        return dict(allocation_bytes=sum(allocation(p) for p in paths if p.is_file()), entries=len(paths))
    namespaces = (base.root, public.directory, scorer.directory)
    rows = [usage(directory) for directory in namespaces]
    shared = (rows[0]['allocation_bytes'] - allocation(base.root/base.manifest.path)
              if published_directory_usage(base.root) is not None
              else sum(allocation(base.root/name) for name in m['files']))
    public_tools, scoring = [row['allocation_bytes'] for row in rows[1:]]
    transfer_entries = max(row['entries'] for row in rows)
    # These are explicit operational reserves; actual original setup/monitor
    # retains its own resource audit. Unknown scientific limits are not filled.
    reserve = 1024**3
    runtime_required = shared + public_tools + scoring + public_bytes + reserve
    setup_required = input_bytes + public_bytes + reserve
    if runtime_required > runtime_bytes or setup_required > workspace_bytes:
        raise ContractError('Fixed original C2 closure/input exceeds admitted volume capacity')
    return dict(shared_runtime_allocation_upper_bytes=shared, public_tool_allocation_upper_bytes=public_tools,
                scorer_allocation_upper_bytes=scoring, public_bytes=public_bytes, input_bytes=input_bytes,
                largest_transfer_payload_upper_bytes=max(shared, public_tools, scoring, public_bytes, input_bytes),
                largest_dependency_transfer_entries=transfer_entries,
                operational_reserve_bytes=reserve, runtime_required_bytes=runtime_required,
                setup_workspace_required_bytes=setup_required, fixed_input_only=True,
                general_legal_candidate_capacity_qualified=False, hard_disk_quota=False)
