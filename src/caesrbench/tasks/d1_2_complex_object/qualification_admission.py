"""Recompute current D1.2 scientific gates from fresh, hash-bound controls."""
from pathlib import Path

FULL_CONTROLS = ('exact','missing_belt','missing_wheels','filled_arm_opening','extra_geometry',
    'textured_card','coarse_0.005','coarse_0.015','coarse_0.04','wrong_color','retessellated','global_similarity')
PROBES = ('table_only_2000','table_transformed_2000','handwheel_only_2000','oversized_plane_2000',
    'wrong_cameras_2000','small_scale_offset_2000','exact_512','exact_8000')


def source_pbr_fidelity(case, evidence):
    """Bind source texels/channels and independently imported native RGB views.

    These fixed conversion tolerances do not alter task scores or defect gates.
    AO remains in ORM red and is not multiplied into Cycles base color.
    """
    import io
    import json
    import struct
    import numpy as np
    from PIL import Image
    from . import readiness as r
    from caesrbench.domains.texture_assets import TextureImage
    root=Path(evidence['root'])
    if not r._inventory(root,evidence['artifacts'],exact=True):return False
    source=Path(evidence['source_path'])
    provenance=r._load(case/'private/provenance.json')
    if r.digest(source)!=evidence['source_sha256'] or evidence['source_sha256']!=provenance['source_sha256']:return False
    if evidence.get('renderer_sha256')!=r.runtime_manifest()['judge']['caesrbench/domains/mesh_renderer.py']:return False
    if r.digest(root/'sources/mesh_renderer.py')!=evidence['renderer_sha256']:return False
    if r.digest(root/'sources/native_parity.py')!=evidence['native_driver_sha256']:return False
    capture=r._load(case/'private/oracle_capture.json')
    native=r._load(root/'native/native_parity.json')
    if (native.get('source_sha256')!=evidence['source_sha256'] or native.get('blender_version')!='4.5.3 LTS'
            or native.get('samples')!=128 or native.get('render_device') not in ('CPU','CUDA')
            or not 0<=native['normalized_bounds_max_error']<=1e-6
            or native['removed_meshes']!=provenance['conversion']['excluded_geometry']):return False
    data=source.read_bytes()
    magic,version,total=struct.unpack_from('<III',data)
    length,kind=struct.unpack_from('<II',data,12)
    if magic!=0x46546c67 or version!=2 or total!=len(data) or kind!=0x4e4f534a:return False
    gltf=json.loads(data[20:20+length]);offset=20+length
    size,kind=struct.unpack_from('<II',data,offset)
    if kind!=0x004e4942:return False
    binary=data[offset+8:offset+8+size]
    materials={m['name']:m for m in gltf['materials']}
    names=provenance['conversion']['source_material_names']
    if len(names)!=len(capture['materials']) or len(set(names))!=len(names):return False
    checked=set()
    for name,material in zip(names,capture['materials']):
        authored=materials[name];pbr=authored['pbrMetallicRoughness']
        if (pbr.get('baseColorFactor',[1]*4)!=[1]*4 or pbr.get('roughnessFactor',1)!=1
                or pbr.get('metallicFactor',1)!=1 or material['color']!=[1]*3
                or material['roughness']!=1 or material['metallic']!=1
                or material['normal_strength']!=authored['normalTexture'].get('scale',1)
                or authored['occlusionTexture']['index']!=pbr['metallicRoughnessTexture']['index']):return False
        for field,info in (('texture',pbr['baseColorTexture']),('orm_texture',pbr['metallicRoughnessTexture']),('normal_texture',authored['normalTexture'])):
            if info.get('texCoord',0)!=0:return False
            texture=gltf['textures'][info['index']]
            image=gltf['images'][texture['source']]
            view=gltf['bufferViews'][image['bufferView']]
            if view.get('buffer',0)!=0:return False
            start=view.get('byteOffset',0)
            decoded=Image.open(io.BytesIO(binary[start:start+view['byteLength']])).convert('RGB')
            canonical=TextureImage(*decoded.size,decoded.tobytes()).png()
            record=capture['textures'][material[field]]
            if canonical!=(case/'private'/record['file']).read_bytes():return False
            checked.add(material[field])
    if checked!=set(range(len(capture['textures']))):return False
    metadata=r._load(case/'private/reference.json')
    cameras={c['id']:c for values in metadata['cameras'].values() for c in values}
    rendered={row['id']:row for row in native['renders']}
    if set(rendered)!=set(cameras) or len(native['renders'])!=len(cameras):return False
    for name,camera in cameras.items():
        row=rendered[name]
        path=r._safe(root/'native',row['file'])
        if r.digest(path)!=row['sha256']:return False
        prediction=np.asarray(Image.open(path).convert('RGB'),dtype=float)/255
        reference=np.asarray(Image.open(case/camera['image']).convert('RGB'),dtype=float)/255
        if prediction.shape!=reference.shape:return False
        with np.load(case/camera['auxiliary']) as z:mask=z['silhouette'].astype(bool)
        if mask.shape!=reference.shape[:2] or not mask.any():return False
        error=np.abs(prediction-reference)
        if float(error.mean())>=.005 or float(error[mask].mean())>=.005:return False
    return True


def private_inputs(metadata, manifest):
    """Derive mandatory evaluator inputs from the case, never a staging claim."""
    names={'private/reference.json','private/reference.npz'}
    for camera in metadata['cameras']['inputs']:
        names.add(camera.get('geometry_auxiliary') or camera['auxiliary'])
    for camera in metadata['cameras']['hidden']:
        names.add(camera['image'])
        for key in ('mask','source_mask','auxiliary','geometry_auxiliary','silhouette_mask','silhouette_valid'):
            if camera.get(key):names.add(camera[key])
    result={}
    for name in names:
        path=Path(name)
        if path.is_absolute() or '..' in path.parts or not path.parts or path.parts[0]!='private':
            raise ValueError('Evaluator input must stay within private case data')
        result[path.relative_to('private').as_posix()]=manifest[name]
    return result


def private_binding(root, metadata, manifest, launch_inputs, staged_inputs):
    from . import readiness as r
    expected=private_inputs(metadata,manifest)
    return (launch_inputs==staged_inputs==expected
        and r._inventory(Path(root)/'private',expected,exact=True))


def staging_transport(root):
    """Match controller inventories to the independently retained upload receipts."""
    from . import readiness as r
    from caesrbench.runtime.artifact_transport import snapshot
    from caesrbench.runtime.compressed_artifact import inventory_hash
    root=Path(root)
    for slot,folder in (('runtime','stage/runtime-bundle'),('capture','captures'),('private','private')):
        receipt=r._load(r._safe(root,f'stage/backend/stage-{slot}-transport.json'))
        expected=inventory_hash(snapshot(root/folder))
        if (receipt.get('status')!='staged' or receipt.get('guest_path')!='/stage/'+slot
                or receipt.get('inventory_sha256')!=expected
                or receipt.get('transport',{}).get('inventory_sha256')!=expected):return False
    return True


def cpu_binding(measurement, *, manifest, runtime, frozen_sha256, weights_sha256, source_sha256):
    return (measurement.get('device')=='CPU' and measurement.get('case_manifest')==manifest
        and measurement.get('runtime_manifest')==runtime
        and measurement.get('frozen_code_manifest_sha256')==frozen_sha256
        and measurement.get('weights_sha256')==weights_sha256
        and measurement.get('source_sha256')==source_sha256)


def thresholds(reports, probes, known, imperfect, convergence):
    """Preserve defect, shortcut, invariance and stability requirements."""
    score=lambda name: reports[name]['primary_score']
    geom=lambda name: reports[name]['geometry_diagnostic']
    table=probes['table_only_2000']['geometry']
    checks=dict(
        exact_score_above_99=score('exact')>99,
        geometry_defects_reduce_score=all(score(n)<score('exact') for n in ('missing_belt','missing_wheels','filled_arm_opening','extra_geometry','textured_card')),
        coarsening_monotonic=score('exact')>score('coarse_0.005')>score('coarse_0.015')>score('coarse_0.04'),
        wrong_color_reduces_score=score('wrong_color')<score('exact'),
        retessellation_within_half_point=abs(score('retessellated')-score('exact'))<.5,
        similarity_within_half_point=abs(score('global_similarity')-score('exact'))<.5,
        camera_independence=abs(probes['wrong_cameras_2000']['geometry']-geom('exact'))<1e-12,
        partial_alignment_retains_90pct_known_pose_credit=table>=.9*known['table_only']['known_pose_geometry'],
        partial_frame_invariance=abs(table-probes['table_transformed_2000']['geometry'])<.01,
        imperfect_frame_invariance=set(imperfect)=={'coarse_0.015','extra_geometry'} and all(x['difference']<.01 for x in imperfect.values()),
        small_scale_offset_invariance=probes['small_scale_offset_2000']['geometry']>.99,
        partial_shortcuts_below_correct_table=all(probes[n]['geometry']<table for n in ('handwheel_only_2000','oversized_plane_2000')),
        sample_count_stability=abs(probes['exact_512']['geometry']-probes['exact_8000']['geometry'])<.01,
        observed_region_precision_contract_implemented=all(r['observed_region']['version']=='d1.2-input-ray-region-v1' for r in reports.values()))
    from .scoring import summarize
    import copy
    high=copy.deepcopy(reports['exact']); high['appearance']=copy.deepcopy(convergence)
    for row in high['appearance']['views']:
        if row['samples']!=512:raise ValueError('Convergence must use512samples')
        row['samples']=128  # Compare formula only; this is explicitly a512sample control.
    summarize(high,[x['id'] for x in reports['exact']['appearance']['views']])
    checks['shared_appearance_convergence_within_half_point']=abs(high['primary_score']-score('exact'))<.5
    checks['depth_and_silhouette_convergence']=all(abs(a['reconstruction']['depth_consistency']-b['reconstruction']['depth_consistency'])<1e-6 and a['silhouette']==b['silhouette'] for a,b in zip(reports['exact']['appearance']['views'],convergence['views']))
    return checks


def verify(case,audit,manifest,frozen_root):
    from . import readiness as r
    from caesrbench.runtime.d1_profiles import stage_allocation
    from caesrbench.runtime.d1_1_stages import verify_resources
    from caesrbench.runtime.artifact_transport import snapshot
    from caesrbench.runtime.compressed_artifact import inventory_hash
    root=Path(audit['controls_root']).resolve(); result=root/'results'
    if audit.get('version')!='d1.2-shared-scientific-controls-v1' or Path(audit['case']).resolve()!=case or audit['case_manifest']!=manifest:return False
    # Acquisition reuse is limited to identical source bytes; old scores are not evidence.
    source=Path(audit['reference_source_case'])
    for name in manifest:
        if name.startswith(('public/observations/','private/')) and name not in ('private/reference.json','private/scoring_revision.json'):
            if r.digest(case/name)!=r.digest(source/name):return False
    old=r._load(source/'private/reference.json'); current=r._load(case/'private/reference.json')
    changed={'scoring_profile','scoring_version','distance_bands'}
    if {k:v for k,v in old.items() if k not in changed}!={k:v for k,v in current.items() if k not in changed}:return False
    if r._load(case/'private/oracle_capture.json').get('version')=='mesh-capture-v4-pbr-dev':
        if not source_pbr_fidelity(case,audit['source_fidelity']):return False
    for name,sha in audit['artifacts'].items():
        if r.digest(r._safe(root,name))!=sha:return False
    stage=r._load(root/'stage_report.json');launch=r._load(root/'launch.json')
    required={'stage_report.json','launch.json','cleanup.json','results/defect_summary.json','results/geometry_probes.json','results/partial_alignment_diagnostic.json','results/imperfect_frame_probe.json','results/convergence_high.json'}
    required|={f'results/reports/{n}.json' for n in FULL_CONTROLS}
    required|={f'results/reports/probe_{n}.json' for n in PROBES}
    if not required<=audit['artifacts'].keys():return False
    expected=r.runtime_manifest()['judge'].copy()
    worker=Path(audit['worker_source']);expected['control_worker.py']=r.digest(worker)
    if expected!=stage['runtime_sha256'] or expected!=launch['runtime_sha256'] or not r._inventory(root/'stage/runtime-bundle',expected,exact=True):return False
    for key,folder in (('capture','captures'),('private','private'),('public','public')):
        if launch['inputs'][key]!=stage['inputs'][key] or not r._inventory(root/folder,launch['inputs'][key],exact=True):return False
    if not private_binding(root,current,manifest,launch['inputs']['private'],stage['inputs']['private']):return False
    if not staging_transport(root):return False
    if not r._inventory(Path(audit['fixture_source_root']),launch['inputs']['capture'],exact=True):return False
    # Every control uses the current private reference and actual public acquisition.
    for name in manifest:
        if name.startswith('public/') and not name.startswith('public/interface/') and name not in ('public/TASK.md','public/budget.json'):
            if r.digest(root/name)!=manifest[name]:return False
    for name,sha in r.runtime_manifest()['public_interface'].items():
        if r.digest(root/'public'/name)!=sha:return False
    allocation=stage_allocation('D1.2','judge',active_seconds=7200)
    verify_resources(stage['final_resources'],allocation.execution)
    setup=stage['setup'];timing=stage['timing']
    if not (stage['status']=='complete' and stage['cleanup_confirmed'] is True and stage['execution']['exit_code']==0 and stage['execution']['cleanup_confirmed'] is True
        and setup['ready'] is True and setup['allocation']['execution']==allocation.execution.to_dict()
        and setup['effective_renderer']['device']=='CUDA' and setup['effective_renderer']['version']=='4.5.3 LTS'
        and setup['runtime']['network']=='none' and 'H100' in stage['final_resources']['gpu']
        and timing['active_budget_seconds']==7200 and 0<timing['active_seconds']<=7200 and timing['budget_exhausted'] is False):return False
    if stage['transfer']['transport']['inventory_sha256']!=inventory_hash(snapshot(result)):return False
    if not r._cleanup(r._load(root/'cleanup.json'),{'scientific_controls':root/'stage'}):return False
    frozen=r._load(frozen_root.parent/'frozen_code_manifest.json')
    if not r._supervisor_sources(root,('stage',),frozen):return False
    reports={name:r._load(result/'reports'/f'{name}.json') for name in FULL_CONTROLS}
    summary=r._load(result/'defect_summary.json')
    if set(summary)!=set(FULL_CONTROLS):return False
    hidden=[c['id'] for c in current['cameras']['hidden']]
    for name,report in reports.items():
        if not r._scores({'scores':report},hidden) or not 0<summary[name]['seconds']<=1200:return False
        if summary[name]['score']!=report['primary_score'] or summary[name]['geometry']!=report['geometry_diagnostic']:return False
        from ..d1_common.metrics import geometry_bands
        if [x['band'] for x in report['bands']]!=list(geometry_bands(current['normalization_scale'])):return False
        if abs(sum(x['soft_f'] for x in report['bands'])/3-report['geometry_diagnostic'])>1e-12:return False
    probes=r._load(result/'geometry_probes.json')
    if set(probes)!=set(PROBES):return False
    for name,row in probes.items():
        measured=r._load(result/'reports'/f'probe_{name}.json')
        if row['geometry']!=measured['geometry_diagnostic'] or not 0<row['seconds']<=1200:return False
    imperfect=r._load(result/'imperfect_frame_probe.json')
    for name,row in imperfect.items():
        raw=r._load(result/'reports'/f'{name}_transformed.json')
        if row['original']!=reports[name]['geometry_diagnostic'] or row['transformed']!=raw['geometry_diagnostic'] or row['difference']!=abs(row['original']-row['transformed']):return False
    checks=thresholds(reports,probes,r._load(result/'partial_alignment_diagnostic.json'),imperfect,r._load(result/'convergence_high.json'))
    cpu_root=Path(audit['cpu_root'])
    if not r._inventory(cpu_root,audit['cpu_artifacts'],exact=True):return False
    cpu=r._load(cpu_root/'report.json');measurement=r._load(cpu_root/'measurement.json')
    from ..d1_common.perceptual import DEFAULT_WEIGHTS, WEIGHTS_SHA256
    if r.digest(DEFAULT_WEIGHTS)!=WEIGHTS_SHA256:return False
    if not r._scores({'scores':cpu},hidden) or not cpu_binding(measurement,manifest=manifest,
        runtime=r.runtime_manifest(),frozen_sha256=r.digest(frozen_root.parent/'frozen_code_manifest.json'),
        weights_sha256=WEIGHTS_SHA256,source_sha256=r.digest(audit['cpu_source'])):return False
    checks['cpu_cuda_within_half_point']=abs(cpu['primary_score']-reports['exact']['primary_score'])<.5
    return all(checks.values())
