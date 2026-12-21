"""Versioned engineering stage interface for joint D2 reconstruction.

These exports define isolated development and judge stages for unofficial
hosted pilots and local integration. They do not qualify an official launch;
legacy animation stages remain unchanged.
"""
import asyncio
import json
import time
from pathlib import Path
from caesrbench.domains.reconstruction_capture import TASKS
from caesrbench.runtime.d2_profiles import stage_allocation
from caesrbench.runtime import d1_1_stages as shared
from caesrbench.runtime.kubernetes_backend import KubernetesSandbox, InvalidArtifact
from caesrbench.runtime.d2_reconstruction_submission import inspect_package, inspect_snapshot, worker_validator, validate_submission_policy, profile_id, STAGES


def public_interface(task_id, *, admitted_mode=None):
    profile_id(task_id)
    package = Path(__file__).resolve().parents[1]
    names = ('reconstruction_capture', 'traffic_scene_scope', 'reconstruction_geometry', 'reconstruction_sdk', 'reconstruction_build',
             'reconstruction_tool', 'reconstruction_preview', 'animation_sdk', 'animation_capture', 'animated_scene',
             'animation_motion_policy', 'animation_contact_policy', 'animation_preview',
             'mesh_scene', 'camera_projection', 'scene_limits', 'texture_assets',
             'reconstruction_render', 'mesh_renderer', 'procedural_materials',
             'embedded_textures', 'reconstruction_flexible', 'reconstruction_surface_anchors')
    result = {'interface/caesrbench/__init__.py': b'',
              'interface/caesrbench/domains/__init__.py': b''}
    for name in names:
        result[f'interface/caesrbench/domains/{name}.py'] = (package / f'domains/{name}.py').read_bytes()
    dependencies = ('perception/png.py', 'perception/evidence.py',
                    'runtime/d2_reconstruction_submission.py', 'runtime/source_fetch.py',
                    'tasks/d1_1_primitive_scene/blender_submission.py')
    for name in dependencies:
        result['interface/caesrbench/' + name] = (package / name).read_bytes()
        parent = Path(name).parent
        while str(parent) != '.':
            result['interface/caesrbench/' + parent.as_posix() + '/__init__.py'] = b''
            parent = parent.parent
    result['interface/blender_submission.py'] = worker_validator(task_id)
    if task_id == 'D2.4':
        result['interface/D24_RECONSTRUCTION.md'] = (package/'domains/D24_RECONSTRUCTION.md').read_bytes()
    if admitted_mode not in (None, 'validation', 'official'):
        raise ValueError('Unknown admission mode')
    from .d2_instructions import interface_readme
    result['interface/README.md'] = interface_readme(task_id).encode()
    # Keep the old filename as an exact alias, never a conflicting second guide.
    result['interface/STATUS.md'] = result['interface/README.md']
    return result


def install_interface(public, task_id, *, admitted_mode=None, preserve_prompt=False):
    """Install runtime tools; operational refreshes retain frozen task instructions."""
    public = Path(public)
    if preserve_prompt and not (public / 'TASK.md').is_file():
        raise ValueError('Cannot preserve missing case TASK.md')
    validate_submission_policy(json.loads((public / 'scene_contract.json').read_text()))
    for name, data in public_interface(task_id, admitted_mode=admitted_mode).items():
        path = public / name
        if path.exists() and path.read_bytes() != data:
            raise ValueError('SDK collision: ' + name)
        path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(data)
    budget = {'task_id': task_id, 'profile': profile_id(task_id),
              'submission_mode': 'scene', 'package_bytes': 512 * 1024**2,
              'qualification': 'proposed_existing_allocation_not_requalified',
              'official_run': False, 'benchmark_eligible': False, 'submission_bytes': 512 * 1024**2,
              'capture_bytes': 512 * 1024**2,
              'stages': {r: allocation_disclosure(task_id, r) for r in STAGES}}
    (public / 'budget.json').write_text(json.dumps(budget, indent=2) + '\n')
    if not preserve_prompt:
        from caesrbench.tasks.d2_reconstruction.prompt import write_prompt
        write_prompt(public)


def runtime_files(task_id, role):
    """Curated runnable local stage scripts, no hosted qualification implied."""
    profile_id(task_id)
    if role not in STAGES:
        raise ValueError('Unknown reconstruction runtime stage')
    package = Path(__file__).resolve().parents[1]
    result = _provisioning_files(task_id, role)
    if role == 'development':
        return result
    paths = ['domains/' + n + '.py' for n in (
        'reconstruction_capture','traffic_scene_scope','reconstruction_geometry','animation_capture','animated_scene','animation_motion_policy',
        'animation_contact_policy','mesh_scene','camera_projection','scene_limits','texture_assets','animation_preview','mesh_renderer',
        'reconstruction_render','procedural_materials','embedded_textures','reconstruction_flexible','reconstruction_surface_anchors')]
    paths += ['perception/png.py', 'perception/evidence.py', 'runtime/d2_reconstruction_submission.py',
              'tasks/d1_1_primitive_scene/blender_submission.py',
              'tasks/c1_scoring.py','tasks/c1_scoring_adapters.py','tasks/d2_reconstruction/evaluation.py','tasks/d2_reconstruction/rigid_frames.py',
              'tasks/d2_reconstruction/metric_policy.py', 'tasks/d1_common/metrics.py',
              *['tasks/d2_reconstruction/'+name+'.py' for name in (
                  'supported_evaluation','supported_policy','supported_images','supported_motion','traffic_scene_appearance',
                  'supported_motion_diagnostics','supported_geometry','supported_visual',
                  'supported_nominal_lidar','supported_markers','arctic_object_marker_adapter',
                  'supported_arctic_hybrid','supported_nominal_boxes','supported_context_rgb')],
              'tasks/d2_1_single_object_motion/geometry_pass.py',
              'tasks/d2_common/evaluation.py','tasks/d2_common/real_case.py']
    result['caesrbench/__init__.py'] = b''
    for name in paths:
        result['caesrbench/' + name] = (package / name).read_bytes()
        parent = Path(name).parent
        while str(parent) != '.':
            result['caesrbench/' + parent.as_posix() + '/__init__.py'] = b''
            parent = parent.parent
    result['judge.py'] = b'''import json,sys
from pathlib import Path
sys.path.insert(0,"/stage/runtime")
from caesrbench.domains.animation_capture import parse_json
from caesrbench.tasks.d2_reconstruction.evaluation import evaluate,InvalidSubmissionError
from caesrbench.runtime.d2_reconstruction_submission import inspect_package
# The evaluator checks private reference validity before returning agent errors.
submission=Path("/stage/submission")
contract=parse_json(Path("/public/scene_contract.json").read_bytes())
inspect_package(submission,contract["task_id"])
capture=submission/"reconstruction.json"
value=None
if capture.is_file() and capture.stat().st_size<=512*1024**2:
    try:value=parse_json(capture.read_bytes())
    except (ValueError,UnicodeError,RecursionError):pass
root=Path("/work/case");root.mkdir()
(root/"public").symlink_to("/public",target_is_directory=True)
(root/"private").symlink_to("/stage/private",target_is_directory=True)
try:report=evaluate(value,root)
except InvalidSubmissionError as error:
    report={"status":"invalid_submission","overall_score":0.,"reason":str(error),"qualified":False,"official_run_qualified":False}
output=Path("/work/results/report.json");output.parent.mkdir(parents=True,exist_ok=True)
output.write_text(json.dumps(report,indent=2,allow_nan=False)+"\\n")
'''
    return result


# The already audited D3 wheel is reused for terminal Python contact judging.
# It is not injected into Blender Python, and D2.1 does not install it.
FCL_WHEEL = ('cp310',
    'bf/a4/d9cf98b28370dd98ac36468e20a516987d34267d4127b286665147bf44c9/python_fcl-0.7.0.11-cp310-cp310-manylinux_2_24_x86_64.manylinux_2_28_x86_64.whl',
    'f12e028d8de44f9aa6a3b34d44ca6757c9ef9f252aa477161559fe2a91d5a47c')


def allocation_disclosure(task_id, role, *, active_seconds=None, admitted_mode=None):
    """Direct-scene stages; all authoring and export consume development time."""
    if role not in STAGES:
        raise ValueError("Direct reconstruction has no build stage")
    result = stage_allocation(task_id, role, active_seconds=active_seconds).disclosure()
    result.update(profile=profile_id(task_id), submission_format=profile_id(task_id),
                  capture_format='d2-reconstruction-v2' if task_id == 'D2.4' else 'd2-reconstruction-v1',
                  purpose={'development':'agent_development_and_export',
                           'judge':'numeric_scene_judging'}[role],
                  executes_submission_program=role == 'development',
                  rendering={'engine':'CYCLES','device':'CUDA','gpu_count':1,
                             'settings_source':'scene_contract.json/render_settings',
                             'cpu_fallback':False},
                  qualification='engineering_unqualified',official_run=False,benchmark_eligible=False)
    if admitted_mode is not None:
        if admitted_mode not in ('validation', 'official'):
            raise ValueError('Unknown admission mode')
        result.update(qualification='release_admitted' if admitted_mode == 'official' else 'admission_route_validation',
                      official_run=admitted_mode == 'official', benchmark_eligible=False)
    return result


def _provisioning_files(task_id, role):
    """Only generic infrastructure warmup; no legacy task scoring or builds."""
    result = shared.runtime_files('build')
    result.pop('build.py')
    result['warmup.py'] = shared.WARMUP.replace('2147483648',
        str(stage_allocation(task_id, role).execution.guest_file_bytes)).encode()
    if task_id == 'D2.2':
        scientific = result['scientific_runtime.py'].decode()
        scientific = scientific.replace("if __name__ == '__main__':",
            'WHEELS += '+repr((FCL_WHEEL,))+"\n\nif __name__ == '__main__':")
        result['scientific_runtime.py'] = scientific.encode()
        result['warmup.py'] = (b"import fcl\nassert fcl.__version__ == '0.7.0.11'\n" +
            b"print('CAESRBENCH_FCL_VERSION='+fcl.__version__,flush=True)\n" + result['warmup.py'])
    result['scientific_runtime.py'] += b'''
# Remove installation-only files from the immutable public evidence inventory.
import shutil
runtime_root = Path('/runtime' if os.environ.get('CAESRBENCH_RUNTIME_VOLUME') == '1'
                    else '/workspace/session/rootfs')
shutil.rmtree(runtime_root/'public/wheels', ignore_errors=True)
(runtime_root/'public/gpu_probe').unlink(missing_ok=True)
(runtime_root/'usr/bin/caesrbench-scene').unlink(missing_ok=True)
(runtime_root/'usr/bin/caesrbench-animation').unlink(missing_ok=True)
launcher = runtime_root/'usr/bin/caesrbench-reconstruction'
launcher.write_text('#!/usr/bin/python3\\nimport runpy,sys\\nsys.path.insert(0,"/public/interface")\\nrunpy.run_module("caesrbench.domains.reconstruction_tool",run_name="__main__")\\n')
launcher.chmod(0o755)
'''
    return result


async def prepare_stage(root, task_id, role, public, *, inputs=None, active_seconds=None,
                        factory=KubernetesSandbox, setup_seconds=1200, admission=None):
    """Preflight immutable inputs, then provision a fresh isolated hosted stage.

    Scene receipts are checked statically. Private data is admitted only to a
    judge; development never stages it. No submitted Python executes here.
    """
    profile_id(task_id)
    if role not in STAGES:
        raise ValueError('Unknown reconstruction stage')
    admitted_mode = None
    admission_receipt = None
    if admission is not None:
        from caesrbench.runtime.d2_reconstruction_release import resolve_admission, validate_operational_public
        manifest, admission_receipt = resolve_admission(admission, task=task_id)
        admitted_mode = admission['mode']
        validate_operational_public(public, manifest)
        actual = stage_allocation(task_id, role, active_seconds=active_seconds)
        expected = manifest['resources'][role]
        if actual.active_seconds != expected['active_seconds'] or actual.execution.to_dict() != expected['execution']:
            raise ValueError('Admitted stage resources differ from release')
    public = Path(public)
    required = public_interface(task_id, admitted_mode=admitted_mode)
    for name, data in required.items():
        path = public/name
        if not path.is_file() or path.is_symlink() or path.read_bytes() != data:
            raise ValueError('Joint reconstruction public SDK missing or stale: '+name)
    contract = json.loads((public/'scene_contract.json').read_text())
    validate_submission_policy(contract)
    if contract.get('task_id') != task_id or contract.get('design_version') != 'd2-joint-reconstruction-v1':
        raise ValueError('Public case does not match the requested reconstruction task')
    from caesrbench.runtime.public_stream import inventory
    inventory(public, task_id)
    from caesrbench.runtime.artifact_transport import snapshot
    allowed = {'development':set(), 'judge':{'submission','private'}}[role]
    for slot, directory in (inputs or {}).items():
        if slot not in allowed:
            raise ValueError('Input slot is not allowed in this reconstruction stage: '+slot)
        snapshot(directory)
    if role == 'judge':
        if set(inputs or {}) != {'submission', 'private'}:
            raise ValueError('Judge requires a sealed submission and private references')
        inspect_package(inputs['submission'], task_id)
    allocation = stage_allocation(task_id, role, active_seconds=active_seconds)
    root = Path(root)
    try:
        backend, report = await shared.prepare_stage(root, role, public, inputs=inputs,
            active_seconds=allocation.active_seconds, factory=factory, setup_seconds=setup_seconds,
            allocation_override=allocation, runtime_override=runtime_files(task_id, role),
            public_task_id=task_id, require_interface_parity=False, development_source_policy='d2')
    except BaseException:
        # Shared provisioning owns and confirms cleanup even for cancellation.
        path = root/'setup.json'
        if path.is_file():
            report = json.loads(path.read_text())
            report['allocation'] = allocation_disclosure(task_id,role,active_seconds=allocation.active_seconds, admitted_mode=admitted_mode)
            report.update(profile=profile_id(task_id),official_run=admitted_mode == 'official',benchmark_eligible=False, admission=admission_receipt)
            path.write_text(json.dumps(report,indent=2)+'\n')
        raise
    report['allocation'] = allocation_disclosure(task_id,role,active_seconds=allocation.active_seconds, admitted_mode=admitted_mode)
    report.update(profile=profile_id(task_id),official_run=admitted_mode == 'official',benchmark_eligible=False,
                  qualification='release_admitted' if admitted_mode == 'official' else ('admission_route_validation' if admitted_mode else 'engineering_unqualified'),
                  admission=admission_receipt)
    (root/'setup.json').write_text(json.dumps(report,indent=2)+'\n')
    return backend, report


async def run_stage(root, task_id, role, public, input_dir, *, seconds=None,
                    factory=KubernetesSandbox, setup_seconds=1200, private=None, admission=None):
    """Run one bounded fresh judge; collect opaque outputs and close it."""
    if role != 'judge':
        raise ValueError('Direct reconstruction has no build stage; use development for export')
    root=Path(root)
    accepted = inspect_snapshot(input_dir,task_id)
    if private is None:
        raise ValueError('Judge requires independently curated private references')
    inputs={'submission':input_dir,'private':private}
    allocation=stage_allocation(task_id,role,active_seconds=seconds)
    backend,setup=await prepare_stage(root,task_id,role,public,inputs=inputs,
        active_seconds=allocation.active_seconds,factory=factory,setup_seconds=setup_seconds,admission=admission)
    report={'task_id':task_id,'profile':profile_id(task_id),'role':role,'setup':setup,
            'submission_digest':accepted['digest'],
            'status':'infrastructure_failed','qualification':setup.get('qualification','engineering_unqualified'),
            'official_run':setup.get('official_run',False),'benchmark_eligible':False,
            'admission':setup.get('admission')}
    timer=None
    try:
        result,timer=await shared.run_active(backend,['python3','/stage/runtime/'+role+'.py'],allocation.active_seconds)
        report['execution']=result
        report['final_resources']=await shared.final_resources(backend)
        if result.get('cleanup_confirmed') is not True:
            raise RuntimeError('Stage process cleanup unconfirmed')
        if result.get('exit_code')!=0:
            report.update(shared.stage_failure(result,setup,report['final_resources'],untrusted_builder=False))
        else:
            source='results'
            started=time.monotonic()
            try:
                report['artifact']=await asyncio.wait_for(backend.collect_directory(root/source,source=source,compressed=True),600)
                report['status']='evaluated'
                if role=='judge':
                    report['scores']=json.loads((root/source/'report.json').read_text())
            except InvalidArtifact:
                report.update(status='infrastructure_failed',reason='invalid_stage_artifact')
            finally:
                report['transfer_seconds']=time.monotonic()-started
    finally:
        try:
            if backend.clean:
                try:report['logs']=await asyncio.wait_for(backend.collect_development_records(root/'logs'),600)
                except Exception as error:report.update(status='infrastructure_failed',log_collection_error=type(error).__name__)
        finally:
            report['cleanup_confirmed']=await backend.close()
        if timer:
            timer.cleaned();report['timing']=timer.report()
        if not report['cleanup_confirmed']:report['status']='infrastructure_failed'
        (root/'report.json').write_text(json.dumps(report,indent=2)+'\n')
    return report


async def build_submission(root, task_id, submission, public, **kwargs):
    raise ValueError('Direct reconstruction has no build stage; export during development')


async def judge_capture(root, task_id, capture, private, public, **kwargs):
    return await run_stage(root,task_id,'judge',public,capture,private=private,**kwargs)
