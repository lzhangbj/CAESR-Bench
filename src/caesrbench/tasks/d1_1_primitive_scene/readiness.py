"""Fail-closed, case-bound admission for the D1.1 direct-scene workflow.

Raw artifacts, measured resources, scientific controls, regression tests and an
explicit review all remain mandatory. Qualification pilots are unofficial.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path

RECEIPT = 'private/qualification/readiness.json'
VERSION = 'd1.1-direct-blend-readiness-v1'
INPUT_IDS = tuple(f'image_{i:02d}' for i in range(6))
HIDDEN_IDS = tuple(f'hidden_{i:02d}' for i in range(6))
REVIEW_CHECKS = ('reference_scope','numerical_evidence_reuse','oracle_parity',
    'pilot_without_intervention','pilot_network_and_assets','resource_scope','submission_boundary')
REQUIRED_EVIDENCE = ('scientific_audit','oracle_build','oracle_judge','oracle_cleanup',
    'oracle_capture_parity','pilot','pilot_cleanup','pilot_launch','frozen_runtime_manifest',
    'frozen_code_manifest','case_manifest','regression')
HOST_FILES = ('__init__.py','__main__.py','cli.py','domains/__init__.py','tasks/__init__.py',
    'domains/scene_limits.py','tasks/registry.py')
HOST_TREES = ('runtime','agents','core','perception','configs','tasks/d1_1_primitive_scene')
CLOSURE_FILES = ('runtime/d1_1_evaluation.py','runtime/d1_cli.py',
    'tasks/d1_1_primitive_scene/readiness.py','tasks/d1_1_primitive_scene/images_only_task.py','tasks/registry.py')

def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for part in iter(lambda: stream.read(1024**2), b''):
            h.update(part)
    return h.hexdigest()

def manifest_digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()

def _load(path):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('Duplicate qualification JSON key')
            result[key] = value
        return result
    return json.loads(Path(path).read_text(), object_pairs_hook=pairs,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Nonfinite qualification JSON')))

def _safe(root, name):
    root = Path(root).resolve()
    relative = Path(name)
    if relative.is_absolute() or not relative.parts or '..' in relative.parts:
        raise ValueError('Unsafe evidence inventory path')
    current = root
    for part in relative.parts:
        current = current/part
        if current.is_symlink():
            raise ValueError('Evidence inventory must not follow links')
    if not current.is_file():
        raise ValueError('Missing bound evidence file: ' + name)
    return current

def _number(value, low, high):
    try:
        return type(value) in (int, float) and math.isfinite(value) and low <= value <= high
    except OverflowError:
        return False

def _inventory(root, expected, *, exact=False):
    if not expected or not all(digest(_safe(root, name)) == sha for name, sha in expected.items()):
        return False
    if exact:
        actual = {p.relative_to(root).as_posix() for p in Path(root).rglob('*') if p.is_file()
                  and '__pycache__' not in p.parts and p.suffix != '.pyc'}
        return actual == set(expected)
    return True

def _cleanup(rows, roots):
    if type(rows) is not list or len(rows) != len(roots) or {r.get('stage') for r in rows} != set(roots):
        return False
    for row in rows:
        owner = _load(roots[row['stage']]/'backend/ownership.json')
        if (row.get('pod_absent') is not True or row.get('api_status') != 404
                or row.get('pod') != owner['name']
                or ('uid' in row and row['uid'] != owner['uid'])):
            return False
    return True

SUPERVISOR_SOURCES = ('src/caesrbench/__init__.py', 'src/caesrbench/core/__init__.py', 'src/caesrbench/core/codec.py', 'src/caesrbench/core/errors.py', 'src/caesrbench/domains/__init__.py', 'src/caesrbench/domains/scene_limits.py', 'src/caesrbench/runtime/__init__.py', 'src/caesrbench/runtime/artifact_transport.py', 'src/caesrbench/runtime/compressed_artifact.py', 'src/caesrbench/runtime/cpu_isolation.py', 'src/caesrbench/runtime/d1_1_profiles.py', 'src/caesrbench/runtime/d2_profiles.py', 'src/caesrbench/runtime/development_proxy.py', 'src/caesrbench/runtime/execution_profiles.py', 'src/caesrbench/runtime/gpu_compatibility.py', 'src/caesrbench/runtime/gvisor_preflight.py', 'src/caesrbench/runtime/probes/blender_runtime.py', 'src/caesrbench/runtime/probes/cpu_isolation.c', 'src/caesrbench/runtime/probes/development_guest.py', 'src/caesrbench/runtime/probes/development_runtime.py', 'src/caesrbench/runtime/probes/gpu_compatibility.c', 'src/caesrbench/runtime/probes/kubernetes_network.c', 'src/caesrbench/runtime/probes/resource_limits.c', 'src/caesrbench/runtime/public_stream.py', 'src/caesrbench/runtime/resource_qualification.py', 'src/caesrbench/runtime/source_policy.py', 'src/caesrbench/tasks/__init__.py', 'src/caesrbench/tasks/d1_1_primitive_scene/__init__.py', 'src/caesrbench/tasks/d1_1_primitive_scene/blender_submission.py')

from caesrbench.runtime.d2_reconstruction_submission import supervisor_validator_sources as _reconstruction_sources
from caesrbench.runtime.d3_construction_submission import supervisor_validator_sources as _construction_sources
SUPERVISOR_SOURCES = tuple(sorted(set(SUPERVISOR_SOURCES) | set(_reconstruction_sources()) | set(_construction_sources())))

BOOTSTRAP_EMPTY_INITIALIZERS = {'src/caesrbench/tasks/d1_1_primitive_scene/__init__.py',
    'src/caesrbench/tasks/__init__.py','src/caesrbench/domains/__init__.py'}

def _supervisor_sources(base, roles, frozen):
    expected={name:hashlib.sha256(b'').hexdigest() if name in BOOTSTRAP_EMPTY_INITIALIZERS else frozen[name]
              for name in SUPERVISOR_SOURCES}
    worker=frozen['src/caesrbench/runtime/probes/session_worker.py']
    return all(_load(base/role/'backend/source-manifest.json')==expected
               and _load(base/role/'backend/worker-source.json')=={'sha256':worker} for role in roles)

def case_manifest(case):
    root=Path(case).resolve()
    cameras=_load(root/'private/reference/cameras.json')
    if (len(cameras)!=12 or {c['id'] for c in cameras}!=set(INPUT_IDS+HIDDEN_IDS)
           ):
        raise ValueError('Expected D1.1 six-input/six-hidden 512-square camera inventory')
    names=[p.relative_to(root).as_posix() for directory in ('public','private')
           for p in (root/directory).rglob('*') if p.is_file()
           and not p.is_relative_to(root/'private/qualification')]
    from caesrbench.perception.png import decode_rgb_png
    for name in INPUT_IDS:
        image=decode_rgb_png(_safe(root,'public/observations/'+name+'.png').read_bytes())
        if (image.width,image.height)!=(512,512):
            raise ValueError('D1.1 observations must be 512 square')
    return {name:digest(_safe(root,name)) for name in sorted(names)}


def runtime_manifest():
    from caesrbench.runtime.d1_1_stages import runtime_files
    from caesrbench.runtime.d1_1_development import operational_public_bundle
    from caesrbench.runtime.d1_1_profiles import stage_allocation
    from caesrbench.runtime.kubernetes_backend import IMAGE
    from caesrbench.perception.evidence import RGBImage
    png=RGBImage(512,512,b'\0'*(512*512*3)).png()
    public=operational_public_bundle({name:png for name in INPUT_IDS},stage_allocation('development'),
        runtime_inventory=dict(blender='4.5.3',terminal_python='3.10.12',blender_python='3.11.11',
            terminal_packages=dict(numpy='1.26.4',scipy='1.15.3',pillow='11.3.0'),
            blender_packages=dict(numpy='1.26.4',scipy='1.15.3',pillow='11.3.0'),
            image_digest=IMAGE,render_device='CUDA',network='proxy_only',
            runtime_qualification='controlled evaluation; specification not a frozen release'),evaluation=True)
    result={role:{name:hashlib.sha256(data).hexdigest() for name,data in runtime_files(role).items()}
            for role in ('development','build','judge')}
    result['public_interface']={name:hashlib.sha256(data).hexdigest() for name,data in public.items() if name.startswith('interface/')}
    return result


def _case_interface_manifest(case, operational):
    """Bind the two exact STATUS documents emitted by maintained packaging.

    Agent pilots use operational_public_bundle; private scientific controls and
    direct reference runs may stage the generic prepared case package instead.
    Only this non-executable status document differs. All SDK/scoring documents
    and executable files retain the same exact required hashes.
    """
    from caesrbench.tasks.d1_1_primitive_scene.public_package import package
    case=Path(case);name='interface/STATUS.md';expected=dict(operational)
    actual=(case/'public'/name).read_bytes()
    if hashlib.sha256(actual).hexdigest()==expected[name]:return expected
    generic=package({key:(case/'public/observations'/(key+'.png')).read_bytes() for key in INPUT_IDS})[name]
    if actual!=generic:raise ValueError('Unrecognized case STATUS document')
    expected[name]=hashlib.sha256(generic).hexdigest()
    return expected


def _host_name(name):
    return (name in HOST_FILES or ('src/caesrbench/'+name in SUPERVISOR_SOURCES)
            or any(name.startswith(tree+'/') for tree in HOST_TREES)) and Path(name).suffix in ('.py','.c','.json')


def code_manifest():
    root=Path(__file__).resolve().parents[2]
    result={role+'/'+name:sha for role,files in runtime_manifest().items() for name,sha in files.items()}
    names={p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file()
           and '__pycache__' not in p.parts and _host_name(p.relative_to(root).as_posix())}
    names.update(HOST_FILES)
    for name in sorted(names):
        result['controller/'+name]=digest(_safe(root,name))
    return result


def _controller_binding(frozen):
    def selected(name):
        return ('src/caesrbench/'+name in SUPERVISOR_SOURCES or (name not in CLOSURE_FILES
            and not name.startswith(tuple('runtime/'+prefix for prefix in ('d1_2','d1_3','d1_4','d1_5','d2','d3')))))
    current={k.removeprefix('controller/'):v for k,v in code_manifest().items() if k.startswith('controller/')}
    old={k.removeprefix('src/caesrbench/'):v for k,v in frozen.items() if k.startswith('src/caesrbench/')}
    names={n for n in current if selected(n)}
    old_names={n for n in old if _host_name(n) and selected(n)}
    rows={name:dict(passed=current.get(name)==old.get(name) and name in current and name in old,
                   current_sha256=current.get(name),frozen_sha256=old.get(name)) for name in sorted(names|old_names)}
    return dict(passed=bool(rows) and names==old_names and all(r['passed'] for r in rows.values()),files=rows)


def _stage(report,role):
    from caesrbench.runtime.d1_1_profiles import stage_allocation
    from caesrbench.runtime.d1_1_stages import verify_resources
    allocation=stage_allocation(role)
    setup,timing=report.get('setup',{}),report.get('timing',{})
    resources=report.get('final_resources',{})
    try:verify_resources(resources,allocation.execution)
    except (KeyError,TypeError,ValueError,RuntimeError):return False
    return (report.get('role')==role and report.get('status')==('built' if role=='build' else 'evaluated')
        and (role!='build' or (report.get('purpose')=='scene_preparation'
            and report.get('submission_format')=='d1-blend-scene-v1' and report.get('executes_submission_program') is False))
        and setup.get('allocation',{}).get('execution')==allocation.execution.to_dict()
        and setup.get('allocation',{}).get('active_seconds')==allocation.active_seconds
        and timing.get('active_budget_seconds')==allocation.active_seconds
        and _number(timing.get('active_seconds'),.000001,allocation.active_seconds)
        and timing.get('budget_exhausted') is False and timing.get('cleanup_recorded') is True
        and setup.get('ready') is True and setup.get('cpu_enforcement') in ('cpuset','cpu_quota','quota')
        and setup.get('runtime',{}).get('network')=='none' and setup.get('runtime',{}).get('offline_packages') is True
        and setup.get('effective_renderer',{}).get('version')=='4.5.3 LTS'
        and setup.get('effective_renderer',{}).get('device')=='CUDA' and 'H100' in resources.get('gpu','')
        and report.get('execution',{}).get('exit_code')==0
        and report.get('execution',{}).get('cleanup_confirmed') is True and report.get('cleanup_confirmed') is True)


def _scores(score):
    if not isinstance(score,dict):return False
    components=score.get('components',{})
    quality=dict(samples=4096,adaptive_sampling=False,denoising=False,seed=0)
    policy=score.get('render_policy',{})
    expected={(role,name) for role,ids in (('reference',HIDDEN_IDS),('submission_hidden',HIDDEN_IDS),
        ('submission_input_diagnostic',INPUT_IDS)) for name in ids}
    receipts=policy.get('render_receipts',[])
    if not (score.get('status')=='scored' and score.get('metric_version')=='d1.1-shared-metrics-v1'
            and score.get('evaluation_version')=='d1.1-r4096-shared-v1' and _number(score.get('summary'),0,100)
            and all(_number(components.get(k),0,1) for k in ('geometry','depth_consistency','appearance'))
            and abs(score['summary']-100*(.5*components['geometry']+.25*components['depth_consistency']+.25*components['appearance']))<1e-8
            and score.get('sample_count')==50000 and score.get('strict_capture_inventory') is True
            and all(policy.get(k)==v and type(policy.get(k)) is type(v) for k,v in quality.items())
            and policy.get('reference_source')=='fresh static-capture renders'
            and policy.get('reference_directory')=='reference-r4096'
            and len(receipts)==18 and {(v.get('role'),v.get('view')) for v in receipts}==expected
            and all(all(v.get(k)==n and type(v.get(k)) is type(n) for k,n in quality.items()) for v in receipts)):
        return False
    views=score.get('views',[]);inputs=score.get('input_diagnostics',[])
    return (len(views)==6 and {v.get('id') for v in views}==set(HIDDEN_IDS)
        and len(inputs)==6 and {v.get('id') for v in inputs}==set(INPUT_IDS)
        and all(_number(v.get('depth_consistency'),0,1) and _number(v.get('foreground_rgb_mae'),0,1)
                and type(v.get('foreground_pixels')) is int and v['foreground_pixels']>0 for v in views)
        and all(_number(v.get('rgb_mae'),0,1) for v in inputs))


def _render_artifacts(results):
    from caesrbench.perception.png import decode_rgb_png
    paths=[results/(name+'.png') for name in INPUT_IDS+HIDDEN_IDS]
    paths += [results/'reference-r4096'/(name+'.png') for name in HIDDEN_IDS]
    return all((decode_rgb_png(path.read_bytes()).width,decode_rgb_png(path.read_bytes()).height)==(512,512) for path in paths)


def _artifact_chain(base, submission, build, judge):
    from caesrbench.runtime.artifact_transport import snapshot
    from caesrbench.runtime.compressed_artifact import inventory_hash
    if _load(base/'build/report.json') != build or _load(base/'judge/report.json') != judge:
        return False
    if _load(base/'judge/results/report.json') != judge['scores']:
        return False
    package_sha=inventory_hash(snapshot(submission))
    capture_sha=inventory_hash(snapshot(base/'build/capture'))
    for path, expected, guest in (
            (base/'build/backend/stage-submission-transport.json',package_sha,'/stage/submission'),
            (base/'judge/backend/stage-capture-transport.json',capture_sha,'/stage/capture')):
        record=_load(path)
        if (record.get('status')!='staged' or record.get('guest_path')!=guest
                or record.get('inventory_sha256')!=expected
                or record.get('transport',{}).get('inventory_sha256')!=expected):
            return False
    return (build['capture']['transport']['inventory_sha256']==capture_sha
            and judge['results']['transport']['inventory_sha256']==inventory_hash(snapshot(base/'judge/results')))

def _capture_semantics(reference, prepared):
    """Recompute semantic parity; .blend float/custom-normal encoding is lossy."""
    def close(a, b):
        if isinstance(a, list):
            return isinstance(b, list) and len(a) == len(b) and all(close(x, y) for x, y in zip(a, b))
        return _number(a, -1e100, 1e100) and _number(b, -1e100, 1e100) and abs(a-b) <= 1e-6
    if len(reference['meshes']) != len(prepared['meshes']):
        return False
    for a, b in zip(reference['meshes'], prepared['meshes']):
        if a['triangles'] != b['triangles'] or a['materials'] != b['materials'] or not close(a['vertices'], b['vertices']):
            return False
        if a.get('uvs') != b.get('uvs') or len(a['normals']) != len(b['normals']):
            return False
        for corners in b['normals']:
            if len(corners) != 3:
                return False
            for n in corners:
                if len(n) != 3 or not all(_number(x, -1, 1) for x in n) or abs(math.sqrt(sum(x*x for x in n))-1) > 1e-4:
                    return False
    if reference.get('textures', []) != prepared.get('textures', []):
        return False
    for key, scalar_fields in (('materials', ('color','roughness','metallic')), ('lights', ('matrix','color','power','size'))):
        if len(reference[key]) != len(prepared[key]):
            return False
        for a, b in zip(reference[key], prepared[key]):
            if not all(close(a[field], b[field]) for field in scalar_fields):
                return False
            if key == 'materials' and a.get('texture') != b.get('texture'):
                return False
            if key == 'lights' and (a['kind'] != b['kind'] or (a['kind'] == 'AREA' and not close(a['size_y'], b['size_y']))):
                return False
    if not all(close(reference['environment'][k], prepared['environment'][k]) for k in ('color','strength')):
        return False
    a, b = ({c['id']: c for c in obj['cameras']} for obj in (reference, prepared))
    def intrinsic_close(x,y):
        # Lens/sensor fields pass through Blender float32 storage. Two relative
        # float32 roundoffs plus the absolute floor cover the conversion chain.
        return (_number(x,-1e100,1e100) and _number(y,-1e100,1e100)
                and abs(x-y)<=1e-6+2*2**-23*max(abs(x),abs(y)))
    return (set(a)==set(b) and len(a)==6
        and all(close(a[key][field],b[key][field]) for key in a for field in ('world_from_camera','distortion'))
        and all(intrinsic_close(a[key][field],b[key][field]) for key in a for field in ('fx','fy','cx','cy','skew')))

NUMERICAL_MODULES = ('tasks/d1_1_primitive_scene/evaluation.py',
    'tasks/d1_common/metrics.py','tasks/d1_common/image_metrics.py','tasks/d1_common/perceptual.py',
    'tasks/d1_1_primitive_scene/geometry_alignment.py','domains/mesh_renderer.py',
    'domains/mesh_scene.py','domains/camera_projection.py','domains/texture_assets.py','domains/scene_limits.py')
CONTROL_NAMES = ('oracle','global_similarity','global_scale_small','global_scale_large','merged_mesh','wrong_cameras',
    'textured_panel','wrong_geometry','object_offset_0.02','object_offset_0.05','object_offset_0.1','object_offset_0.2',
    'wrong_color','table_only','retessellated','missing_one_object','missing_one_object_transformed',
    'table_only_transformed','wrong_geometry_transformed','paired_correct_twin','paired_wrong_evidence',
    'paired_blind_twin','maintained_large_capture')


def _control_thresholds(reports):
    def component(name,key):return reports[name]['components'][key]
    checks={}
    for name in ('oracle','merged_mesh','wrong_cameras'):
        checks[name]=reports[name]['summary']>=99 and all(component(name,k)>=.99 for k in ('geometry','depth_consistency'))
    for name in ('global_similarity','global_scale_small','global_scale_large','retessellated'):
        checks[name]=reports[name]['summary']>=95 and all(component(name,k)>=.99 for k in ('geometry','depth_consistency'))
    for name in ('wrong_geometry','table_only','textured_panel','table_only_transformed','wrong_geometry_transformed','paired_blind_twin'):
        checks[name]=component(name,'geometry')<.5
    checks['wrong_color']=component('wrong_color','appearance')<.5
    checks['offset_monotonic']=all(component('object_offset_'+str(a),'geometry')>component('object_offset_'+str(b),'geometry')
                                 for a,b in ((.02,.05),(.05,.1),(.1,.2)))
    checks['partial_between_table_and_oracle']=(component('table_only','geometry')<component('missing_one_object','geometry')<component('oracle','geometry'))
    checks['partial_global_gauge']=all(abs(component('missing_one_object',key)-component('missing_one_object_transformed',key))<=.02
                                      for key in ('geometry','depth_consistency'))
    checks['paired_correct']=reports['paired_correct_twin']['summary']>=99
    checks['paired_wrong_evidence']=component('paired_wrong_evidence','appearance')<.5
    return checks


def _scientific_provenance(case,fresh,aggregate,stage,frozen_root):
    from caesrbench.runtime.artifact_transport import snapshot
    from caesrbench.runtime.compressed_artifact import inventory_hash
    controls_root=Path(fresh['stage_report']).parent;stage_root=controls_root/'stage'
    for key in ('stage_report','cleanup','fixture_metadata','provenance'):
        if digest(fresh[key])!=fresh[key+'_sha256']:return False
    provenance=_load(fresh['provenance']);metadata=_load(fresh['fixture_metadata'])
    sources={f'src/caesrbench/{name}':digest(frozen_root/'src/caesrbench'/name) for name in NUMERICAL_MODULES}
    if not (aggregate.get('source_sha256')==sources==stage.get('source_sha256')==stage.get('actual_staged_source_sha256')
            ==provenance.get('source_sha256')==provenance.get('actual_staged_source_sha256')):return False
    baseline=runtime_manifest();runtime=dict(baseline['judge'])
    baseline['public_interface']=_case_interface_manifest(case,baseline['public_interface'])
    for name in ('control_case.py','control_driver.py'):
        row=fresh['control_sources'][name]
        if digest(row['path'])!=row['sha256']:return False
        runtime[name]=row['sha256']
    preparer=fresh['control_sources']['prepare_controls.py']
    if digest(preparer['path'])!=preparer['sha256']:return False
    runtime['control_config.json']=digest(controls_root/'control_config.json')
    source_manifest=stage_root/'runtime-bundle/control_source_manifest.json'
    if _load(source_manifest)!=sources:return False
    runtime['control_source_manifest.json']=digest(source_manifest)
    if (runtime!=stage.get('runtime_expected_sha256') or runtime!=stage.get('runtime_actual_sha256')
            or runtime!=provenance.get('runtime_expected_sha256')
            or not _inventory(stage_root/'runtime-bundle',runtime,exact=True)):return False
    config=_load(controls_root/'control_config.json')
    if len(config)!=len(CONTROL_NAMES) or {r.get('name') for r in config}!=set(CONTROL_NAMES):return False
    for row in config:
        if row.get('limit_seconds')!=1200 or row.get('reference')!=('twin' if row['name'].startswith('paired_') else 'original'):return False
    public=_load(stage_root/'backend/public-bundle.json')
    if (public.get('status')!='public_ready' or public.get('guest_root_readonly') is not True
            or any(public['sha256'].get(name)!=sha for name,sha in baseline['public_interface'].items())):return False
    frozen=_load(frozen_root.parent/'frozen_code_manifest.json')
    if not _supervisor_sources(controls_root,('stage',),frozen):return False
    for slot,folder in (('capture','captures'),('private','private')):
        expected=provenance['input_sha256'][slot]
        if stage.get('input_sha256',{}).get(slot)!=expected or not _inventory(controls_root/folder,expected,exact=True):return False
        transfer=_load(stage_root/f'backend/stage-{slot}-transport.json')
        sha=inventory_hash(snapshot(controls_root/folder))
        if transfer.get('status')!='staged' or transfer.get('inventory_sha256')!=sha or transfer.get('transport',{}).get('inventory_sha256')!=sha:return False
    for path in (controls_root/'private/original').iterdir():
        if digest(path)!=digest(case/'private/reference'/path.name):return False
    a=_load(controls_root/'private/original/capture.json');b=_load(controls_root/'private/twin/capture.json')
    if any(a[k]!=b[k] for k in ('meshes','cameras','lights','environment')) or a['materials']==b['materials']:return False
    required=dict(partial_gauge_abs_geometry_delta_max=.02,partial_gauge_abs_depth_consistency_delta_max=.02,
        equivalent_geometry_min=.99,equivalent_depth_consistency_min=.99,equivalent_summary_min=95,
        oracle_summary_min=99,monotonic_offset_geometry='strictly decreasing',bad_geometry_max=.5,wrong_color_max=.5)
    stress=metadata['stress']
    return (metadata.get('predeclared_thresholds')==required and set(metadata.get('control_order',[]))==set(CONTROL_NAMES)
            and stress.get('vertices')==500000 and stress.get('triangles')==1000000
            and stress.get('decoded_texture_pixels')==32000000)


def _case_coverage(case):
    import numpy as np
    seen={label:0 for label in range(2,7)}
    for name in INPUT_IDS:
        labels=np.frombuffer((case/'private/reference'/(name+'.labels.u16')).read_bytes(),dtype='<u2').reshape(512,512)
        for label in seen:
            y,x=np.where(labels==label)
            seen[label]+=int(bool(len(x)) and min(int(x.max()-x.min()+1),int(y.max()-y.min()+1))>=30)
    if any(count<2 for count in seen.values()):return False
    for name in HIDDEN_IDS:
        labels=np.frombuffer((case/'private/reference'/(name+'.labels.u16')).read_bytes(),dtype='<u2').reshape(512,512)
        support=np.frombuffer((case/'private/reference'/(name+'.supported.u8')).read_bytes(),dtype='u1').reshape(512,512)
        if not ((labels>=2)&(support>0)).any():return False
    return True


def _acquisition_asset_matches(case,source,name):
    """Allow exact acquisition bytes or the maintained lossless public PNG export."""
    original=_safe(source,name).read_bytes();current=_safe(case,name).read_bytes()
    if current==original:return True
    if name not in {'public/observations/'+n+'.png' for n in INPUT_IDS}:return False
    from caesrbench.perception.png import decode_rgb_png
    image=decode_rgb_png(original)
    return (image.width,image.height)==(512,512) and current==image.png()


def _scientific_controls(case,audit,manifest,frozen_root):
    """Require fresh current-policy controls; historical scores are context only."""
    if audit.get('status')!='passed' or Path(audit['case']).resolve()!=case:
        return False
    required_assets={name for name in manifest if name.startswith('private/reference/')} | {
        'public/observations/'+name+'.png' for name in INPUT_IDS}
    assets=audit['case_assets']
    if not required_assets<=assets.keys():return False
    for name in required_assets:
        row=assets[name]
        if row['current_sha256']!=manifest[name] or row['source_sha256']!=digest(_safe(audit['source_case'],name)):
            return False
        if not _acquisition_asset_matches(case,audit['source_case'],name):return False
    root=Path(__file__).resolve().parents[2]
    for name in NUMERICAL_MODULES:
        row=audit['numerical_dependencies']['src/caesrbench/'+name]
        if digest(root/name)!=row['frozen_sha256'] or digest(frozen_root/'src/caesrbench'/name)!=row['frozen_sha256']:
            return False
    for row in audit.get('historical_reports',{}).values():
        if digest(row['path'])!=row['sha256']:return False
    fresh=audit['fresh_controls'];path=Path(fresh['path'])
    if digest(path)!=fresh['sha256']:return False
    report=_load(path);controls=report['controls']
    if set(controls)!=set(CONTROL_NAMES) or report.get('privileged_controls') is not True or report.get('aggregate_limit_seconds')!=4800:
        return False
    scores={}
    for name,row in controls.items():
        if (row.get('limit_seconds')!=1200 or row.get('exit_code')!=0 or row.get('process_cleanup_confirmed') is not True
                or not _number(row.get('elapsed_seconds'),.000001,1200) or not _scores(row.get('score'))):return False
        raw=Path(row['report_path'])
        if not raw.is_absolute():raw=path.parent/raw
        if raw.resolve()!=(path.parent/name/'results/report.json').resolve():return False
        if _load(raw)!=row['score'] or digest(raw)!=row['report_sha256'] or not _render_artifacts(raw.parent):return False
        scores[name]=row['score']
    if not all(_control_thresholds(scores).values()):return False
    # The dedicated control-stage receipt binds process/resource limits and
    # the actual output inventory independently of this aggregate summary.
    stage=_load(fresh['stage_report']);setup=stage['setup'];timing=stage['timing']
    if stage.get('status')!='complete' or not _scientific_provenance(case,fresh,report,stage,frozen_root):return False
    from caesrbench.runtime.d1_1_profiles import stage_allocation
    from caesrbench.runtime.d1_1_stages import verify_resources
    allocation=stage_allocation('judge',active_seconds=4800)
    verify_resources(stage['final_resources'],allocation.execution)
    if (setup.get('allocation',{}).get('execution')!=allocation.execution.to_dict() or setup.get('ready') is not True
            or setup.get('effective_renderer',{}).get('version')!='4.5.3 LTS'
            or setup.get('effective_renderer',{}).get('device')!='CUDA'
            or setup.get('runtime',{}).get('network')!='none'
            or 'H100' not in stage['final_resources'].get('gpu','')
            or timing.get('active_budget_seconds')!=4800 or not _number(timing.get('active_seconds'),.000001,4800)
            or timing.get('budget_exhausted') is not False
            or stage.get('execution',{}).get('exit_code')!=0
            or stage.get('execution',{}).get('cleanup_confirmed') is not True or stage.get('cleanup_confirmed') is not True):return False
    from caesrbench.runtime.artifact_transport import snapshot
    from caesrbench.runtime.compressed_artifact import inventory_hash
    if stage['transfer']['transport']['inventory_sha256']!=inventory_hash(snapshot(path.parent)):return False
    stage_root=Path(fresh['stage_report']).parent/'stage'
    if not _cleanup(_load(fresh['cleanup']),{'scientific_controls':stage_root}):return False
    return True


def _public_stage_binding(base,roles):
    expected={p.relative_to(base/'public').as_posix():digest(p) for p in (base/'public').rglob('*') if p.is_file()}
    allowed=set(runtime_manifest()['public_interface']) | {'TASK.md','budget.json','observations/manifest.json'} | {
        'observations/'+name+'.png' for name in INPUT_IDS}
    if set(expected)!=allowed:return False
    for role in roles:
        bundle=_load(base/role/'backend/public-bundle.json')
        if bundle.get('status')!='public_ready' or bundle.get('guest_root_readonly') is not True or set(bundle['sha256'])!=allowed:return False
        # Development's trusted deadline publication changes only budget.json;
        # SDK, task instructions and observations must remain byte identical.
        if any(bundle['sha256'][name]!=sha for name,sha in expected.items() if name!='budget.json'):return False
    return True


def _measure(case,evidence,records,manifest):
    root=Path(case).resolve();checks={}
    def check(name,function):
        try:checks[name]=dict(passed=function() is True)
        except (OSError,ValueError,KeyError,TypeError,AttributeError,IndexError,RuntimeError) as exc:
            checks[name]=dict(passed=False,reason=str(exc))
    expected=runtime_manifest()
    pilot=records.get('pilot',{});pilot_root=Path(evidence.get('pilot','.')).parent
    oracle_root=Path(evidence.get('oracle_build','.')).parent.parent
    frozen_root=Path(evidence.get('frozen_code_manifest','.')).parent/'frozen_code'
    build,judge=records.get('oracle_build',{}),records.get('oracle_judge',{})
    check('current_case_bound',lambda: records.get('case_manifest')==manifest)
    check('input_and_hidden_coverage',lambda:_case_coverage(root))
    check('current_runtime_bound',lambda: records.get('frozen_runtime_manifest')==expected)
    check('frozen_code_intact',lambda: _inventory(frozen_root,records['frozen_code_manifest']))
    try:checks['controller_matches_measured_pilot']=_controller_binding(records['frozen_code_manifest'])
    except (OSError,ValueError,KeyError,TypeError) as exc:
        checks['controller_matches_measured_pilot']=dict(passed=False,reason=str(exc))
    check('scientific_controls',lambda: _scientific_controls(root,records['scientific_audit'],manifest,frozen_root))
    for label,report in (('oracle_build',build),('oracle_judge',judge),
                         ('pilot_build',pilot.get('build',{})),('pilot_judge',pilot.get('judge',{}))):
        check(label+'_resources_cleanup_budget',lambda r=report,role=label.split('_')[1]:_stage(r,role))
    check('oracle_complete_score',lambda:_scores(judge.get('scores')) and judge['scores']['summary']>=99)
    check('pilot_complete_score',lambda:_scores(pilot.get('judge',{}).get('scores')))
    for name,base in (('oracle',oracle_root),('pilot',pilot_root)):
        check(name+'_render_artifacts',lambda base=base:_render_artifacts(base/'judge/results'))
    def capture_parity():
        proof=records['oracle_capture_parity'];reference=root/'private/reference/capture.json';capture=oracle_root/'build/capture/capture.json'
        return (digest(reference)==proof['reference_sha256'] and digest(capture)==proof['prepared_sha256']
                and _capture_semantics(_load(reference),_load(capture)))
    check('oracle_capture_parity',capture_parity)
    for name,base,roles in (('oracle',oracle_root,('build','judge')),('pilot',pilot_root,('development','build','judge'))):
        check(name+'_independent_cleanup',lambda name=name,base=base,roles=roles:_cleanup(records[name+'_cleanup'],{role:base/role for role in roles}))
        check(name+'_staged_runtime',lambda base=base,roles=roles,name=name:all(_inventory(base/role/'runtime-bundle',expected[role],exact=True) for role in roles)
              and _inventory(base/'public/interface',{str(Path(n).relative_to('interface')):v for n,v in
                  (_case_interface_manifest(root,expected['public_interface']) if name=='oracle' else expected['public_interface']).items()},exact=True))
        check(name+'_supervisor_sources',lambda base=base,roles=roles:_supervisor_sources(base,roles,records['frozen_code_manifest']))
        check(name+'_public_stage_binding',lambda base=base,roles=roles:_public_stage_binding(base,roles))
    check('oracle_artifact_chain',lambda:_artifact_chain(oracle_root,oracle_root/'submission',build,judge))
    check('pilot_artifact_chain',lambda:_artifact_chain(pilot_root,Path(pilot['development']['snapshot']['path']),pilot['build'],pilot['judge']))
    private_names={'capture.json','cameras.json'}
    for name in INPUT_IDS:
        private_names.update((name+'.depth.f32',name+'.labels.u16','captured_'+name+'.png'))
    for name in HIDDEN_IDS:
        private_names.update(name+'.'+suffix for suffix in ('png','depth.f32','labels.u16','supported.u8'))
    private={name:manifest['private/reference/'+name] for name in private_names if 'private/reference/'+name in manifest}
    from caesrbench.tasks.d1_1_primitive_scene.public_package import package
    exported=package({name:(root/'public/observations'/(name+'.png')).read_bytes() for name in INPUT_IDS})
    public={name:hashlib.sha256(data).hexdigest() for name,data in exported.items() if name.startswith('observations/')}
    oracle_public={name.removeprefix('public/'):sha for name,sha in manifest.items() if name.startswith('public/observations/')}
    check('oracle_inputs_bound',lambda: set(private)==private_names and _inventory(oracle_root/'private',private,exact=True)
          and _inventory(oracle_root/'public',oracle_public))
    check('pilot_inputs_bound',lambda: set(private)==private_names and _inventory(pilot_root/'private-reference',private,exact=True)
          and _inventory(pilot_root/'public',public))
    def accepted():
        from caesrbench.runtime.d1_1_development import inspect_snapshot
        d=pilot['development'];path=Path(d['snapshot']['path'])
        if not path.resolve().is_relative_to((pilot_root/'snapshots').resolve()):return False
        result=inspect_snapshot(path);acceptance=_load(pilot_root/'submission-acceptance.json')
        return (pilot.get('task_id')=='D1.1' and pilot.get('official_run') is False
            and pilot.get('maintainer_intervention') is False and pilot.get('status')=='evaluated'
            and d.get('status')=='frozen' and d.get('stop_reason')=='agent_submitted'
            and d.get('acceptance',{}).get('status')=='submission_accepted'
            and result['digest']==d['snapshot']['digest']==d['acceptance']['digest']==acceptance['digest']
            and {'scene.blend','scene.json','submission.json','summary.md'}<=result['files'].keys()
            and not {'build_scene.py','setup_build.py'} & result['files'].keys())
    check('pilot_accepted_direct_scene',accepted)
    def development():
        from caesrbench.runtime.d1_1_profiles import stage_allocation
        from caesrbench.runtime.d1_1_stages import verify_resources
        d,setup=pilot['development'],pilot['setup'];allocation=stage_allocation('development')
        verify_resources(setup.get('resources',{}),allocation.execution)
        return (d.get('active_budget_seconds')==6000 and _number(d.get('active_elapsed_seconds'),.000001,6000)
            and pilot.get('development_cleanup_confirmed') is True and setup.get('ready') is True
            and setup.get('allocation',{}).get('execution')==allocation.execution.to_dict()
            and 'H100' in setup.get('resources',{}).get('gpu','')
            and setup.get('cpu_enforcement') in ('cpuset','cpu_quota','quota'))
    check('pilot_development_resources_budget',development)
    def launch():
        row=records['pilot_launch']
        from caesrbench.domains.scene_limits import PROFILE
        return (Path(row['case']).resolve()==root and row.get('profile')==PROFILE
            and row.get('official_run') is False and row.get('maintainer_intervention') is False
            and not (Path(evidence['pilot_launch']).parent/'pilot_intervention.json').exists()
            and row.get('case_manifest_sha256')==digest(evidence['case_manifest'])
            and row.get('code_manifest_sha256')==digest(evidence['frozen_code_manifest'])
            and row.get('runtime_manifest_sha256')==digest(evidence['frozen_runtime_manifest']))
    check('pilot_frozen_launch',launch)
    def regression():
        row=records['regression']
        if (row.get('status')!='passed' or row.get('failed')!=0 or not row.get('runs')
                or row.get('code_manifest')!=code_manifest()):return False
        if not {'direct_scene_boundary','d11_scoring','readiness_fail_closed','official_launcher'}<=set(row.get('coverage',[])):return False
        for run in row['runs']:
            if run.get('exit_code')!=0 or not _number(run.get('passed'),1,100000) or digest(run['log'])!=run['log_sha256']:return False
        return bool(row.get('test_files')) and all(digest(path)==sha for path,sha in row['test_files'].items())
    check('regression_tests',regression)
    return checks


def review_template(case, evidence):
    hashes = {key: digest(path) for key, path in evidence.items() if Path(path).is_file()}
    return dict(task_id='D1.1', decision='pending', reviewer='', notes='',
                case_digest=manifest_digest(case_manifest(case)), code_digest=manifest_digest(code_manifest()),
                evidence_digest=manifest_digest(hashes), checks={k: False for k in REVIEW_CHECKS},
                scope='This synthetic primitive-scene case and pinned direct-scene profile only; pilots remain unofficial.')

def prepare(case, evidence, review=None, *, write=True):
    root = Path(case).resolve()
    evidence = {key: str(Path(value).resolve()) for key, value in evidence.items()}
    manifest, code = case_manifest(root), code_manifest()
    checks, records, hashes = {}, {}, {}
    for key in REQUIRED_EVIDENCE:
        try:
            records[key] = _load(evidence[key]); hashes[key] = digest(evidence[key])
        except (OSError, ValueError, KeyError, TypeError) as exc:
            checks['evidence_'+key] = dict(passed=False, reason=str(exc))
    for key, path in evidence.items():
        if key not in hashes:
            try: hashes[key] = digest(path)
            except OSError: pass
    checks.update(_measure(root, evidence, records, manifest))
    approval = _load(review) if review else review_template(root, evidence)
    checks['explicit_evidence_review'] = dict(passed=(approval.get('task_id') == 'D1.1'
        and approval.get('decision') == 'approved'
        and isinstance(approval.get('reviewer'), str) and bool(approval['reviewer'].strip())
        and isinstance(approval.get('notes'), str) and bool(approval['notes'].strip())
        and approval.get('case_digest') == manifest_digest(manifest)
        and approval.get('code_digest') == manifest_digest(code)
        and approval.get('evidence_digest') == manifest_digest(hashes)
        and all(approval.get('checks', {}).get(key) is True for key in REVIEW_CHECKS)))
    ready = bool(checks) and all(row['passed'] is True for row in checks.values())
    result = dict(version=VERSION, task_id='D1.1', ready=ready, scientific_admission=ready,
                  benchmark_eligible=ready, status='qualified' if ready else 'qualification_pending',
                  blockers=[key for key, row in checks.items() if not row['passed']], checks=checks,
                  case_manifest=manifest, case_digest=manifest_digest(manifest), code_manifest=code,
                  evidence=evidence, evidence_sha256=hashes, review=approval,
                  review_path=str(Path(review).resolve()) if review else None,
                  review_sha256=digest(review) if review else None, official_results_selected=False)
    if write:
        target = root/RECEIPT; target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(result, indent=2, allow_nan=False)+'\n')
    return result

def status(case):
    """Recompute gates without rewriting receipts; stale or missing evidence fails closed."""
    try:
        receipt = Path(case)/RECEIPT
        record = _load(receipt)
        if record.get('version') != VERSION or record.get('task_id') != 'D1.1' or record.get('ready') is not True:
            return dict(ready=False, blockers=record.get('blockers', ['qualification_pending']))
        if (record['case_manifest'] != case_manifest(case) or record['code_manifest'] != code_manifest()
                or record['case_digest'] != manifest_digest(record['case_manifest'])):
            raise ValueError('Case or runtime changed after qualification')
        if any(digest(path) != record['evidence_sha256'][key] for key, path in record['evidence'].items()):
            raise ValueError('Qualification evidence changed')
        if not record.get('review_path') or digest(record['review_path']) != record['review_sha256']:
            raise ValueError('Qualification review changed')
        measured = prepare(case, record['evidence'], record['review_path'], write=False)
        if not measured['ready']:
            raise ValueError('Qualification gates no longer pass: '+', '.join(measured['blockers']))
        return dict(ready=True, blockers=[], case_digest=record['case_digest'], receipt_sha256=digest(receipt))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, RuntimeError) as exc:
        return dict(ready=False, blockers=[str(exc)])

def require_ready(case):
    result = status(case)
    if not result['ready']:
        raise ValueError('D1.1 is not qualified: '+', '.join(result['blockers']))
    return result

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--case', required=True, type=Path); p.add_argument('--evidence', type=Path)
    p.add_argument('--review', type=Path); p.add_argument('--write-review-template', type=Path)
    a = p.parse_args(); evidence = _load(a.evidence) if a.evidence else None
    if a.write_review_template:
        a.write_review_template.write_text(json.dumps(review_template(a.case, evidence or {}), indent=2)+'\n')
    result = prepare(a.case, evidence, a.review) if evidence is not None else status(a.case)
    print(json.dumps(result, indent=2)); return 0 if result['ready'] else 2

if __name__=='__main__':
    raise SystemExit(main())
