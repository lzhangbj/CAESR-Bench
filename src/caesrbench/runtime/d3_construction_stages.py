"""Curated native-construction stage payloads; hosted qualification is pending.

The existing sandbox/controller owns isolation and clocks. Development sees only
public tools. A separate native worker sees accepted artifacts and query jobs,
never reference answers. The numeric judge sees captures and private references,
never submitted Blender files or executable code. These payloads alone are not
an official launch path and deliberately provide no inferred resource budgets.
"""
from pathlib import Path
from caesrbench.tasks.d3_construction.contract import profile_id

PUBLIC_MODULES=(
    'tasks/c1_scoring.py','domains/construction_support.py',
    'tasks/d3_common/bvh.py','domains/d3_geometry.py',
    'domains/animated_scene.py','domains/animation_capture.py',
    'domains/construction_surface.py','domains/construction_topology.py',
    'domains/construction_jobs.py','domains/construction_preflight.py','domains/construction_example.py',
    'tasks/d3_construction/robot_schedule.py',
    'tasks/d3_construction/dress.py','domains/construction_dress.py','domains/construction_materials.py',
    'tasks/d3_construction/dress_reconstruction_policy.py',


    'tasks/d3_construction/workshop_interior.py',
    'tasks/d3_construction/contract.py','tasks/d3_construction/horse_contract.py',
    'tasks/d3_construction/horse_images.py',
    'tasks/d3_construction/evaluation_schedule.py',
    'tasks/d3_construction/landscape_policy.py',
    'tasks/d3_construction/landscape_requirements_v2.json',
    'domains/construction_horse.py','domains/construction_artifact.py',
    'domains/construction_worker.py','domains/construction_tool.py',
    'domains/construction_camera.py',

)
# Native camera/CUDA helpers have import dependencies even though geometry is
# exported directly from Blender, not through the legacy numeric scene format.
WORKER_MODULES=PUBLIC_MODULES+(
    'domains/mesh_renderer.py','domains/mesh_scene.py','domains/scene_limits.py',
    'domains/camera_projection.py','domains/texture_assets.py',
)
JUDGE_MODULES=(
    'tasks/c1_scoring.py','tasks/c1_scoring_adapters.py','domains/construction_support.py',
    'tasks/d3_construction/category_quality.py',
    'domains/construction_surface.py','domains/construction_topology.py',
    'tasks/d3_construction/dress.py','tasks/d3_construction/dress_metrics.py','tasks/d3_construction/mesh_identity.py','tasks/d3_construction/sketch_geometry.py',
    'tasks/d3_construction/dress_reconstruction_policy.py','tasks/d3_construction/dress_reconstruction_metrics.py',


    'tasks/d3_construction/workshop_interior.py','tasks/d3_construction/interior_metrics.py',
    'tasks/d3_construction/contract.py','tasks/d3_construction/horse_contract.py',
    'tasks/d3_construction/horse_images.py',
    'tasks/d3_construction/evaluation_schedule.py',
    'tasks/d3_construction/landscape_policy.py',
    'tasks/d3_construction/landscape_requirements_v2.json',
    'tasks/d3_construction/landscape_metrics.py','tasks/d3_construction/landscape_planting.py',
    'tasks/d3_construction/horse_metrics.py','tasks/d3_construction/horse_image_metrics.py',
    'tasks/d3_construction/horse_crossings.py','tasks/d3_construction/evaluation.py',
    'domains/construction_artifact.py','domains/construction_camera.py',
    'tasks/d3_construction/robot_metrics.py','tasks/d3_construction/robot_schedule.py',
    'tasks/d3_construction/robot_exterior.py',


    'tasks/d3_construction/judging.py',
    'tasks/d3_construction/static_spatial.py',
    'tasks/d3_construction/structural_metrics.py','tasks/d3_common/self_intersection.py',
    'tasks/d3_construction/scoring_policy.py','tasks/d3_construction/scoring.py',
    'tasks/d3_construction/scoring_coverage.py','tasks/d3_construction/query_domain.py',
    'tasks/d3_common/bvh.py','domains/d3_geometry.py',
    'domains/animated_scene.py','domains/animation_capture.py','domains/mesh_scene.py',
    'domains/scene_limits.py','domains/camera_projection.py','domains/texture_assets.py',
    'tasks/d1_common/image_metrics.py','tasks/d1_common/perceptual.py','tasks/d1_common/metrics.py',
)


def modules(paths,prefix):
    root=Path(__file__).resolve().parents[1];result={prefix+'caesrbench/__init__.py':b''}
    for name in paths:
        result[prefix+'caesrbench/'+name]=(root/name).read_bytes()
        parent=Path(name).parent
        while str(parent)!='.':
            result[prefix+'caesrbench/'+parent.as_posix()+'/__init__.py']=b'';parent=parent.parent
    return result


def public_interface(task_id, spec=None):
    profile_id(task_id)
    result=modules(WORKER_MODULES,'interface/')
    import json
    from caesrbench.tasks.d3_construction.landscape_policy import policy as landscape_policy
    from caesrbench.tasks.d3_construction.workshop_interior import policy as interior_policy
    from caesrbench.tasks.d3_construction.robot_exterior import policy as exterior_policy
    from caesrbench.tasks.d3_construction.dress import policy as dress_policy
    from caesrbench.tasks.d3_construction.horse_images import policy as horse_policy
    from caesrbench.tasks.d3_construction.contract import current_profile
    if spec is not None and spec.get('profile') != current_profile(task_id):
        raise ValueError('Current D3 public contract required')
    active_spec = spec
    selected = {
        'D3.1': lambda: landscape_policy(active_spec),
        'D3.2': lambda: interior_policy(active_spec),
        'D3.3': exterior_policy,
        'D3.4': lambda: dress_policy(active_spec),
        'D3.5': lambda: horse_policy(active_spec),
    }[task_id]()
    if spec is not None and spec.get('category_scoring'):
        from caesrbench.tasks.c1_scoring import from_contract
        selected={**selected, 'category_scoring':from_contract(spec),
                  'aggregation_note':'category_scoring supplies weighted quality points; c1-score-only-v1 retires quality pass/fail thresholds; inherited measurement formulas and legal-artifact validation remain unchanged'}
    result['evaluation_policy.json']=(json.dumps(selected,indent=2,allow_nan=False)+'\n').encode()
    result['interface/README.md']=(Path(__file__).resolve().parents[1]/'domains/CONSTRUCTION_INTERFACE.md').read_bytes()
    result['interface/CONSTRUCTION_INTERFACE.md']=b'# D3 native interface\n\nRead [README.md](README.md) for the implemented public workflow.\n'
    return result


def runtime_files(task_id,role,spec=None):
    profile_id(task_id)
    if role=='development':return public_interface(task_id,spec)
    if role=='capture':
        result=modules(WORKER_MODULES,'')
        result['capture.py']=b'''import runpy,sys
sys.path.insert(0,"/stage/runtime")
sys.argv=["construction_worker","--","--package","/stage/submission","--job","/stage/query/job.json","--output","/work/capture"]
runpy.run_module("caesrbench.domains.construction_worker",run_name="__main__")
'''
        return result
    if role=='judge':
        paths=JUDGE_MODULES
        result=modules(paths,'')
        result['judge.py']=b'''import json,sys
from pathlib import Path
sys.path.insert(0,'/stage/runtime')
from caesrbench.tasks.d3_construction.evaluation import load_capture
from caesrbench.tasks.d3_construction.judging import evaluate_diagnostics,validate_reference
reference,_=load_capture('/stage/reference')  # Bad reference is an infrastructure error.
policy=json.load(open('/stage/query/policy.json'))
if reference['contract_sha256']!=policy['contract_sha256']:raise ValueError('Reference/public contract mismatch')
if policy['canonical_rig_required'] and not reference.get('canonical_rig_audit',{}).get('passed'):raise ValueError('Invalid canonical reference rig')
validate_reference('/stage/reference',policy['contract'],policy.get('task_metrics'),policy['samples'])
try:
 actual,_=load_capture('/stage/capture')
 if actual['package']!=policy['accepted_receipt']:raise ValueError('Captured package differs from accepted submission')
 result=evaluate_diagnostics('/stage/capture','/stage/reference',samples=policy['samples'],task_policy=policy.get('task_metrics'),contract=policy['contract'],visual_review=policy.get('visual_review'))
except (ValueError,KeyError,TypeError,OSError) as error:
 result={'status':'invalid_submission','reason':str(error),'candidate_score':0.,'candidate_success':False,'official_score':None,'benchmark_eligible':False}
p=Path('/work/results/report.json');p.parent.mkdir(parents=True,exist_ok=True)
p.write_text(json.dumps(result,indent=2,allow_nan=False)+'\\n')
'''
        return result
    raise ValueError('Unknown native construction stage')
