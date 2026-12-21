"""D1.2–D1.5 engineering build/judge adapters using D1.1 sandbox lifecycle.

No official agent runner is invoked by this module. Public SDK excludes sources,
private scoring, references and geometry-registration code.
"""
import asyncio,json,time
from pathlib import Path
from caesrbench.runtime import d1_1_stages as shared
from caesrbench.runtime.d1_profiles import profile_id,stage_allocation
from caesrbench.runtime.d1_submission import inspect_package,worker_validator
from caesrbench.runtime.kubernetes_backend import KubernetesSandbox,InvalidArtifact


def task_profile_signature(data,task_id):
    """Ignore only unreachable literal profile-name returns for other tasks.

    Shared d1_profiles contains names for several concurrently maintained tasks.
    Everything affecting this task, allocation, imports and validation is retained.
    This is deliberately narrower than general semantic code equivalence.
    """
    import ast,hashlib
    tree=ast.parse(data)
    for function in tree.body:
        if not isinstance(function,ast.FunctionDef) or function.name!='profile_id':continue
        keep=[]
        for statement in function.body:
            test=statement.test if isinstance(statement,ast.If) else None
            unrelated=(isinstance(test,ast.Compare) and isinstance(test.left,ast.Name)
                and test.left.id=='task_id' and len(test.ops)==1 and isinstance(test.ops[0],ast.Eq)
                and len(test.comparators)==1 and isinstance(test.comparators[0],ast.Constant)
                and isinstance(test.comparators[0].value,str) and test.comparators[0].value!=task_id
                and not statement.orelse and len(statement.body)==1
                and isinstance(statement.body[0],ast.Return) and isinstance(statement.body[0].value,ast.Constant)
                and isinstance(statement.body[0].value.value,str))
            if not unrelated:keep.append(statement)
        function.body=keep
    return hashlib.sha256(ast.dump(tree,include_attributes=False).encode()).hexdigest()


def public_interface(task_id):
    profile_id(task_id);root=Path(__file__).resolve().parents[1]
    files=['domains/'+n+'.py' for n in ('d1_tool','d1_build','scene_tool','scene_sdk','mesh_scene','mesh_renderer','camera_projection','scene_limits','texture_assets','blend_submission')]
    files+=['perception/png.py','perception/evidence.py','runtime/d1_profiles.py','runtime/d1_submission.py','runtime/d1_1_profiles.py','runtime/execution_profiles.py','tasks/d1_1_primitive_scene/blender_submission.py']
    if task_id=='D1.3':
        files+=['domains/d13_native_scene.py','domains/d13_native_worker.py']
    if task_id=='D1.5':
        files+=['domains/native_scene.py','domains/native_worker.py','domains/native_geometry.py','domains/native_render_policy.json']
    if task_id=='D1.4':
        files+=['domains/human_capture.py','domains/human_schema.py','domains/smplx_numpy.py']
    result={'interface/blender_submission.py':worker_validator(task_id)}
    for name in files:
        result['interface/caesrbench/'+name]=(root/name).read_bytes()
        parent=Path(name).parent
        while str(parent)!='.':
            result['interface/caesrbench/'+parent.as_posix()+'/__init__.py']=b'';parent=parent.parent
    result['interface/caesrbench/__init__.py']=b''
    result['interface/SCENE.md']=(root/'domains/SCENE_INTERFACE.md').read_bytes()
    result['interface/CAMERAS.md']=(root/'domains/CAMERA_INTERFACE.md').read_bytes()
    result['interface/BLEND_SUBMISSION.md']=(root/'domains/BLEND_SUBMISSION.md').read_bytes()
    from caesrbench.runtime.d1_instructions import interface_readme
    result['interface/README.md'] = interface_readme(task_id).encode()
    result['interface/minimal_scene.py'] = (root/'domains/minimal_scene.py').read_bytes()
    if task_id == 'D1.4':
        result['interface/HUMANS.md'] = (root/'domains/HUMAN_INTERFACE.md').read_bytes()
    if task_id in ('D1.3', 'D1.5'):
        name = 'D13_NATIVE_SCENE_INTERFACE.md' if task_id == 'D1.3' else 'NATIVE_SCENE_INTERFACE.md'
        result['interface/STATIC_TASK.md'] = (root/'domains'/name).read_bytes()
        result['interface/SCENE.md'] = result['interface/STATIC_TASK.md']
    return result


def _upgrade_submission_prompt(root, task_id):
    """Adapt a copied historical public task to the current submission contract.

    Reference cases and archived runs are never edited; callers install the SDK
    into the new run's public copy. Generate the current agent contract without private scoring instructions.
    """
    from caesrbench.runtime.d1_instructions import task_prompt
    (root/'TASK.md').write_text(task_prompt(task_id))


def install_interface(public,task_id):
    from caesrbench.runtime.public_stream import PUBLIC_BYTES
    root=Path(public)
    for obsolete in ('interface/SCORING.md', 'interface/STATUS.md',
                     'interface/caesrbench/domains/BLEND_SUBMISSION.md',
                     'interface/caesrbench/domains/CAMERA_INTERFACE.md',
                     'interface/caesrbench/domains/NATIVE_SCENE_INTERFACE.md'):
        path = root/obsolete
        if path.exists(): path.unlink()
    for name,data in public_interface(task_id).items():
        p=root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
    _upgrade_submission_prompt(root, task_id)
    (root/'budget.json').write_text(json.dumps(dict(task_id=task_id,profile=profile_id(task_id),submission_format='d1-blend-scene-v1',official_run=False,stages={role:stage_allocation(task_id,role).disclosure() for role in ('development','build','judge')},source_bytes=(4*1024**3 if task_id in ('D1.3','D1.5') else 512*1024**2),capture_bytes=stage_allocation(task_id,'build').execution.workspace_mib*1024**2,public_bytes=PUBLIC_BYTES[task_id]*1024**2),indent=2)+'\n')


def validate_installed_interface(public,task_id):
    """Return exact additional public files only after curated-byte validation."""
    root=Path(public);allowed=set()
    if (root/'interface').exists():
        for name,data in public_interface(task_id).items():
            p=root/name
            same=p.is_file() and not p.is_symlink() and p.read_bytes()==data
            if (not same and task_id=='D1.4' and name=='interface/caesrbench/runtime/d1_profiles.py'
                    and p.is_file() and not p.is_symlink()):
                try:same=task_profile_signature(p.read_bytes(),task_id)==task_profile_signature(data,task_id)
                except (ValueError,SyntaxError,TypeError):same=False
            if not same:
                raise ValueError('Public interface differs from curated SDK')
            allowed.add(name)
        budget=json.loads((root/'budget.json').read_text())
        if budget.get('task_id')!=task_id or budget.get('profile')!=profile_id(task_id) or budget.get('official_run') is not False:
            raise ValueError('Invalid public budget profile')
        allowed.add('budget.json')
    return allowed


def runtime_files(task_id,role,*,accepted_body_sha256=None,lpips_weights=None):
    if accepted_body_sha256 is not None and (type(accepted_body_sha256) is not str or len(accepted_body_sha256)!=64 or any(c not in '0123456789abcdef' for c in accepted_body_sha256)):
        raise ValueError('Invalid accepted body hash')
    profile_id(task_id);result=shared.runtime_files('build');result.pop('build.py');root=Path(__file__).resolve().parents[1]
    allocation=stage_allocation(task_id,role)
    result['warmup_blender.py']=(f'EXPECTED_GPU_COUNT={allocation.execution.gpu_count}\nEXPECTED_CPU_THREADS={allocation.execution.cpu_cores}\n'.encode()+result['warmup_blender.py'])
    result['warmup.py']=shared.WARMUP.replace('2147483648',str(stage_allocation(task_id,role).execution.guest_file_bytes)).encode()
    if role=='build':
        expression="import sys,runpy;sys.dont_write_bytecode=True;sys.path.insert(0,'/public/interface');sys.argv=['d1_build','--submission','/stage/submission','--public','/public','--output','/work/capture/capture.json'];runpy.run_module('caesrbench.domains.d1_build',run_name='__main__')"
        result['build.py']=('import os\nos.environ["PYTHONDONTWRITEBYTECODE"]="1"\nos.execv(\'/opt/blender/blender\',[\'blender\',\'--background\',\'--factory-startup\',\'--disable-autoexec\',\'--python-exit-code\',\'2\',\'--python-expr\','+repr(expression)+'])\n').encode()
    elif role=='judge':
        for name in ('c1_scoring', 'c1_scoring_adapters'):
            result['caesrbench/tasks/'+name+'.py']=(root/'tasks'/(name+'.py')).read_bytes()
        for name,data in public_interface(task_id).items():
            if name.startswith('interface/caesrbench/'):result[name[len('interface/'):]]=data
        for directory in (('tasks/d1_common','tasks/d1_4_multi_human') if task_id=='D1.4' else ('tasks/d1_common',)):
            for p in (root/directory).glob('*.py'):
                if directory=='tasks/d1_4_multi_human' and p.stem not in ('__init__','body','evaluation','silhouette','scoring'):
                    continue
                result['caesrbench/'+p.relative_to(root).as_posix()]=p.read_bytes()
        result['caesrbench/tasks/d1_1_primitive_scene/geometry_alignment.py']=(root/'tasks/d1_1_primitive_scene/geometry_alignment.py').read_bytes()
        if task_id=='D1.2':
            result['caesrbench/tasks/d1_2_complex_object/__init__.py']=b''
            for name in ('scoring', 'observed_region', 'registration', 'geometry_evaluation'):
                result[f'caesrbench/tasks/d1_2_complex_object/{name}.py']=(root/f'tasks/d1_2_complex_object/{name}.py').read_bytes()
        if task_id=='D1.3':
            result['caesrbench/tasks/d1_3_rigid_objects/__init__.py']=b''
            for module in ('numeric_geometry','observability','precision_sampling','full_geometry','native_judge','readiness','scoring','depth','full_scene'):
                result[f'caesrbench/tasks/d1_3_rigid_objects/{module}.py']=(root/f'tasks/d1_3_rigid_objects/{module}.py').read_bytes()
        if task_id=='D1.5':
            result['caesrbench/tasks/d1_5_street/__init__.py']=b''
            for module in ('contract','scoring','qualification','native_judge','registration'):
                result['caesrbench/tasks/d1_5_street/'+module+'.py']=(root/('tasks/d1_5_street/'+module+'.py')).read_bytes()
            # The private qualification fingerprint includes the exact interface
            # documents, even though the curated public SDK puts them elsewhere.
            for name in ('BLEND_SUBMISSION.md','NATIVE_SCENE_INTERFACE.md','CAMERA_INTERFACE.md'):
                result['caesrbench/domains/'+name]=(root/'domains'/name).read_bytes()
        result['judge.py']=b'''import pathlib,sys,json,os
expression="import sys,runpy;sys.dont_write_bytecode=True;sys.path.insert(0,'/stage/runtime');sys.argv=['d1_judge','--case','/work/case','--capture','/stage/capture/capture.json','--output','/work/results','--device','CUDA'];runpy.run_module('caesrbench.tasks.d1_common.judge',run_name='__main__')"
root=pathlib.Path('/work/case');root.mkdir();(root/'public').symlink_to('/public');(root/'private').symlink_to('/stage/private')
os.execv('/opt/blender/blender',['blender','--background','--factory-startup','--disable-autoexec','--python-exit-code','2','--python-expr',expression])
'''
    elif role!='development':raise ValueError('Unknown static stage')
    if role=='judge' and lpips_weights is not None:
        from caesrbench.tasks.d1_common.perceptual import load_weights
        load_weights(str(Path(lpips_weights).resolve()))
        result['lpips_alex_v01.npz']=Path(lpips_weights).read_bytes()
        result['judge.py']=result['judge.py'].replace(b"'--device','CUDA']",b"'--lpips-weights','/stage/runtime/lpips_alex_v01.npz','--device','CUDA']")
    if task_id=='D1.4' and role=='judge':
        # The controller supplies this binding; it never comes from builder output.
        flags=",'--model-dir','/stage/models','--require-body-binding'"
        if accepted_body_sha256 is not None:
            flags+=",'--accepted-body-sha256',"+repr(accepted_body_sha256)
        result['judge.py']=result['judge.py'].replace(b"'--device','CUDA']",("'--device','CUDA'"+flags+"]").encode())
    return result


async def run_stage(root,task_id,role,public,input_dir,*,private=None,seconds=None,factory=KubernetesSandbox,setup_seconds=1200,model_dir=None,accepted_body_sha256=None,lpips_weights=None):
    if role not in ('build','judge'):raise ValueError('Only frozen engineering stages are exposed')
    if task_id=='D1.3' and role=='judge' and json.loads((Path(public)/'task_profile.json').read_text()).get('capture_format')=='d1.3-frozen-blend-v1':
        if private is None:raise ValueError('Private reference required in judge')
        from .d1_3_evaluation import judge_native
        return await judge_native(root,input_dir,private,public,seconds=seconds,factory=factory,
                                  setup_seconds=setup_seconds,lpips_weights=lpips_weights)
    if task_id=='D1.5' and role=='judge':
        if private is None:raise ValueError('Private reference required only in judge')
        from .d1_5_evaluation import judge_native
        return await judge_native(root,input_dir,private,public,seconds=seconds,factory=factory,
                                  setup_seconds=setup_seconds,lpips_weights=lpips_weights)
    root=Path(root);allocation=stage_allocation(task_id,role,active_seconds=seconds)
    if role=='build':inspect_package(input_dir,task_id);inputs={'submission':input_dir}
    else:
        if private is None:raise ValueError('Private reference required only in judge')
        inputs={'capture':input_dir,'private':private}
    if task_id=='D1.4':
        if model_dir is None:raise ValueError('D1.4 requires pinned generic SMPL-X models')
        from caesrbench.runtime.d1_human import verify_models,accepted_body_hash
        verify_models(model_dir)
        inputs['models']=model_dir
        if role=='build':accepted_body_sha256=accepted_body_hash(input_dir)
    if role=='judge' and lpips_weights is None:
        from caesrbench.tasks.d1_common.perceptual import DEFAULT_WEIGHTS
        lpips_weights=DEFAULT_WEIGHTS
    backend,setup=await shared.prepare_stage(root,role,public,inputs=inputs,active_seconds=allocation.active_seconds,factory=factory,setup_seconds=setup_seconds,allocation_override=allocation,runtime_override=runtime_files(task_id,role,accepted_body_sha256=accepted_body_sha256,lpips_weights=lpips_weights),public_task_id=task_id,require_interface_parity=False)
    report=dict(task_id=task_id,role=role,
        purpose='scene_preparation' if role=='build' else 'judge',
        submission_format='d1-blend-scene-v1',executes_submission_program=False,
        setup=setup,status='infrastructure_failed',official_run=False);timer=None
    if task_id=='D1.4':report['accepted_body_sha256']=accepted_body_sha256
    try:
        result,timer=await shared.run_active(backend,['python3','/stage/runtime/'+('build.py' if role=='build' else 'judge.py')],allocation.active_seconds)
        report['execution']=result;report['final_resources']=await shared.final_resources(backend)
        if result.get('cleanup_confirmed') is not True:raise RuntimeError('Unconfirmed inner process cleanup')
        if result.get('exit_code')!=0:report.update(shared.stage_failure(result,setup,report['final_resources'],scene_preparation=role=='build'))
        else:
            source='capture' if role=='build' else 'results';began=time.monotonic()
            try:
                report['artifact']=await asyncio.wait_for(backend.collect_directory(root/source,source=source,compressed=True),2400 if allocation.snapshot_bytes>512*1024**2 else 600)
                report['status']='built' if role=='build' else 'evaluated'
                if role=='judge':
                    report['scores']=json.loads((root/source/'report.json').read_text())
                    if report['scores'].get('status')=='invalid_submission':
                        report.update(status='submission_failed',reason='invalid_capture')
                    elif report['scores'].get('status')!='evaluated_engineering':
                        report.update(status='infrastructure_failed',reason='unexpected_judge_report')
            except InvalidArtifact:report.update(status='infrastructure_failed',reason='invalid_benchmark_stage_artifact')
            finally:report['transfer_seconds']=time.monotonic()-began
    finally:
        try:
            if backend.clean:
                try:report['logs']=await asyncio.wait_for(backend.collect_development_records(root/'logs'),600)
                except Exception as error:report.update(status='infrastructure_failed',log_collection_error=type(error).__name__)
        finally:report['cleanup_confirmed']=await backend.close()
        if timer:timer.cleaned();report['timing']=timer.report()
        if not report['cleanup_confirmed']:report['status']='infrastructure_failed'
        root.mkdir(parents=True,exist_ok=True);(root/'report.json').write_text(json.dumps(report,indent=2)+'\n')
    return report

async def build_submission(root,task_id,submission,public,**kwargs):return await run_stage(root,task_id,'build',public,submission,**kwargs)
async def judge_capture(root,task_id,capture,private,public,**kwargs):
    if task_id=='D1.5':
        from .d1_5_evaluation import judge_native
        return await judge_native(root,capture,private,public,**kwargs)
    return await run_stage(root,task_id,'judge',public,capture,private=private,**kwargs)
