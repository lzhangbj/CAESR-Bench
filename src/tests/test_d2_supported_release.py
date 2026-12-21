"""Approved real metrics require measured evidence, complete coverage and recovery."""
from copy import deepcopy
import json
from pathlib import Path

import numpy as np
from PIL import Image
import pytest

from caesrbench.runtime import d2_reconstruction_release as release
from caesrbench.tasks.d2_reconstruction.supported_policy import HYBRID_VERSION, IMAGE_VERSION, TRAFFIC_FIVE_VERSION


VERSIONS = [('D2.3',HYBRID_VERSION),('D2.4',IMAGE_VERSION),('D2.5',TRAFFIC_FIVE_VERSION)]
SETTINGS = dict(device='CUDA',samples=64,cpu_threads=2,denoise=False,view_transform='Standard')


def write(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value))
    return path


def policy(version=IMAGE_VERSION):
    return dict(version=version,weights=dict(motion=.5,appearance=.5),scales=dict(landmark_px=5.,rgb=.1),render_settings=SETTINGS)


def score(scoring, task='D2.4', value=.6):
    components = {k:dict(available=True,score=value) for k in scoring['weights']}
    components['appearance'].update(renderer='blender-cycles-v1',render_settings=SETTINGS)
    return dict(task_id=task,metric_version=scoring['version'],weights=scoring['weights'],scales=scoring['scales'],
                overall_score=value*100,components=components,missing_components=[])


def envelope(tmp_path, kind, scoring, task='D2.4', **extra):
    case=tmp_path/'case';write(case/'private/scoring.json',scoring)
    manifest=dict(task_id=task,case=str(case),evidence={},**{k:{} for k in
        ('public_files','private_files','controller_files','settings','resources')})
    artifact=write(tmp_path/'artifact.json',{})
    value=dict(version=release.SUPPORTED_EVIDENCE_VERSION,metric_version=scoring['version'],kind=kind,
               bindings=release.expected_bindings(manifest),artifacts={'fixture':release.descriptor(artifact)},**extra)
    path=write(tmp_path/(kind+'.json'),value)
    manifest['evidence'][kind]=release.descriptor(path)
    return manifest,path,value


@pytest.mark.parametrize('task,version',VERSIONS)
def test_supported_scores_use_exact_metric_and_disclosed_scales(task,version):
    scoring=policy(version);report=score(scoring,task)
    assert release._score(report,scoring,task)==pytest.approx(60.)
    assert release.effective_scales(scoring)==scoring['scales']
    report['scales']={**scoring['scales'],'angular_velocity_deg_s':90.}
    with pytest.raises(ValueError,match='calibration'):release._score(report,scoring,task)
    report=score(scoring,task);report['metric_version']='d2-joint-reconstruction-metrics-v2'
    with pytest.raises(ValueError,match='metric'):release._score(report,scoring,task)


def test_metric_version_cannot_be_reassigned_to_other_real_task():
    scoring=policy(HYBRID_VERSION)
    with pytest.raises(ValueError,match='Unapproved'):release._score(score(scoring),scoring,'D2.4')


@pytest.mark.parametrize('change', ['old_schema','different_metric'])
def test_real_evidence_schema_is_explicitly_versioned(tmp_path,change):
    manifest,path,value=envelope(tmp_path,'oracle',policy())
    release._evidence(manifest,'oracle')
    if change=='old_schema':value['version']=release.EVIDENCE_VERSION
    else:value['metric_version']=HYBRID_VERSION
    write(path,value);manifest['evidence']['oracle']=release.descriptor(path)
    with pytest.raises(ValueError,match='schema|metric'):release._evidence(manifest,'oracle')


@pytest.mark.parametrize('kind', ['hosted_pilot','execution_route'])
def test_real_engineering_smoke_does_not_bypass_recovery_or_final_route(tmp_path,kind):
    scoring=policy();manifest,path,value=envelope(tmp_path,kind,scoring)
    report=write(tmp_path/'report.json',dict(task_id='D2.4',run_kind='maintainer_public_starter_smoke',completed=True,status='evaluated'))
    value['artifacts']['report']=release.descriptor(report);write(path,value)
    manifest['evidence'][kind]=release.descriptor(path)
    with pytest.raises(ValueError,match='real unofficial agent pilot|Final admitted execution route'):
        release._pilot(manifest,scoring,execution_route=kind=='execution_route')


def coverage_fixture(tmp_path,monkeypatch,task='D2.4'):
    # Import the dispatcher before patching the loader, so its module-level
    # alias cannot retain a fixture loader after monkeypatch cleanup.
    from caesrbench.tasks.d2_reconstruction import evaluation,supported_images,supported_evaluation
    from caesrbench.tasks.d2_reconstruction.supported_motion import observation_id
    ids=['a','b'];scoring=policy(IMAGE_VERSION if task=='D2.4' else TRAFFIC_FIVE_VERSION)
    scoring.update(target_weights={'a':.5,'b':.5},surface_claim='approved observations only',source_case_sha256='0'*64)
    scoring['weights']['interaction']=.1
    views=[dict(camera_id='camera',time=float(t),split='novel_time',
        masks=[dict(target_id=x) for x in ids],occlusions=[{}],
        landmarks=[dict(target_id=x,joint_index=0,eligible=True) for x in ids]) for t in (0,1)]
    scoring['image_motion_policy']=dict(temporal_pairs=[dict(start=observation_id(views[0],m),end=observation_id(views[1],m)) for m in views[0]['landmarks']])
    case=tmp_path/'case';file=write(case/'private/images.json',{})
    scoring['images']=dict(path=file.name,sha256=release.file_record(file)['sha256'])
    contract=dict(task_id=task,design_version='d2-joint-reconstruction-v1',renderer='blender-cycles-v1')
    def save():write(case/'public/scene_contract.json',contract);write(case/'private/scoring.json',scoring)
    save()
    def invalid(*args,**kwargs):raise evaluation.InvalidSubmissionError('preflight completed')
    monkeypatch.setattr(evaluation,'evaluate',invalid)
    monkeypatch.setattr(supported_images,'load_supported_images',lambda *a,**k:dict(views=views))
    return case,contract,scoring,views,save


@pytest.mark.parametrize('missing',['mask','landmark','temporal','occlusion'])
def test_malformed_submission_preflight_is_not_complete_reference_admission(tmp_path,monkeypatch,missing):
    case,contract,scoring,views,save=coverage_fixture(tmp_path,monkeypatch)
    release._reference_support(case,contract,scoring)
    if missing=='mask':
        for v in views:v['masks']=v['masks'][:1]
    elif missing=='landmark':
        for v in views:v['landmarks']=v['landmarks'][:1]
        scoring['image_motion_policy']['temporal_pairs']=scoring['image_motion_policy']['temporal_pairs'][:1]
    elif missing=='temporal':scoring['image_motion_policy']['temporal_pairs']=[]
    else:
        for v in views:v['occlusions']=[]
    save()
    with pytest.raises(ValueError,match='support'):release._reference_support(case,contract,scoring)


def test_pending_five_cell_context_cannot_pass_reference_admission(tmp_path,monkeypatch):
    from caesrbench.tasks.d2_reconstruction import supported_context_rgb
    case,contract,scoring,views,save=coverage_fixture(tmp_path,monkeypatch,'D2.5')
    file=write(case/'private/context.json',{})
    scoring['context_rgb']=dict(path=file.name,sha256=release.file_record(file)['sha256']);save()
    monkeypatch.setattr(supported_context_rgb,'validate_context_rgb_reference',lambda *a,**k:dict(complete=False))
    with pytest.raises(ValueError,match='Five-cell context review is incomplete'):
        release._reference_support(case,contract,scoring)


def measured_fixture(tmp_path,monkeypatch):
    scoring=policy();case=tmp_path/'case';case.mkdir()
    manifest=dict(task_id='D2.4',case=str(case))
    paths={}
    for name,value in [('baseline_scores',score(scoring)),('scores',score(scoring,value=.4)),
                       ('capture',{'changed':True}),('baseline_capture',{'changed':False}),
                       ('repeat_capture',{'changed':False}),('repeat_scores',score(scoring))]:
        paths[name]=write(tmp_path/(name+'.json'),value)
    for name in ('image','repeat_image'):
        paths[name]=tmp_path/(name+'.png');Image.fromarray(np.zeros((2,2,3),np.uint8)).save(paths[name])
    monkeypatch.setattr(release,'_supported_capture',lambda path,case:release.read(path))
    monkeypatch.setattr(release,'_supported_render_images',lambda paths,names,*a:{'camera':[paths[names[0]]]})
    return manifest,scoring,paths


@pytest.mark.parametrize('defect',['none','improved','unchanged_capture','missing_component','wrong_metric','roundoff'])
def test_real_calibration_compares_matching_baseline_not_one_minus_score(tmp_path,monkeypatch,defect):
    manifest,scoring,paths=measured_fixture(tmp_path,monkeypatch)
    rows=[dict(component=k,scores='scores',capture='capture',baseline_scores='baseline_scores',
               baseline_capture='baseline_capture',render_batches=['image'],baseline_render_batches=['repeat_image']) for k in scoring['weights']]
    plan=dict(metric_version=scoring['version'],rationale='fixed-scale controls',limitations=['imperfect fit'])
    if defect=='improved':write(paths['scores'],score(scoring,value=.7))
    if defect=='roundoff':write(paths['scores'],score(scoring,value=.6-1e-8))
    if defect=='unchanged_capture':write(paths['capture'],release.read(paths['baseline_capture']))
    if defect=='missing_component':rows=rows[:1]
    if defect=='wrong_metric':plan['metric_version']=HYBRID_VERSION
    if defect=='none':
        result=release._supported_calibration(manifest,scoring,dict(controls=rows),paths,plan)
        assert all(m['credit_drop']==pytest.approx(.2) for m in result['measurements'])
    else:
        with pytest.raises(ValueError):release._supported_calibration(manifest,scoring,dict(controls=rows),paths,plan)


def test_real_repeatability_accepts_imperfect_prediction_and_rejects_changed_capture(tmp_path,monkeypatch):
    manifest,scoring,paths=measured_fixture(tmp_path,monkeypatch)
    paths['scores']=paths['baseline_scores'];paths['capture']=paths['baseline_capture']
    value=dict(render_batches=['image'],repeat_render_batches=['repeat_image'])
    result=release._supported_repeatability(manifest,scoring,value,paths)
    assert result['prediction_score']==60 and not result['synthetic_exact_oracle']
    write(paths['repeat_capture'],{'changed':True})
    with pytest.raises(ValueError,match='different numeric'):release._supported_repeatability(manifest,scoring,value,paths)


@pytest.mark.parametrize('defect',['version','camera','pixels','missing'])
def test_real_render_receipts_bind_gpu_images_and_full_camera_inventory(tmp_path,defect):
    case=tmp_path/'case';scoring=policy()
    camera=dict(id='camera',fx=2.,fy=2.,cx=1.,cy=1.,skew=0,distortion=[0]*5,
                world_from_camera=np.eye(4).tolist(),width=2,height=2,time=.5)
    source=write(case/'private/images.json',dict(views=[dict(camera=camera,masks=[{}],occlusions=[])]))
    scoring['images']=dict(path=source.name,sha256=release.file_record(source)['sha256'])
    batch=tmp_path/'batch';batch.mkdir()
    image=batch/'image.png';Image.fromarray(np.zeros((2,2,3),np.uint8)).save(image)
    row=dict(camera={k:v for k,v in camera.items() if k not in ('width','height','time')},width=2,height=2,
             image=image.name,sha256=release.file_record(image)['sha256'])
    receipt=dict(proof=dict(device='CUDA',blender_version='4.5.3 LTS',settings=SETTINGS,jobs=1),views=[row])
    path=write(batch/'receipt.json',receipt)
    assert release._supported_render_images({'batch':path},['batch'],scoring,case)
    if defect=='version':receipt['proof']['blender_version']='4.3.0'
    elif defect=='camera':receipt['views'][0]['camera']['fx']=3.
    elif defect=='pixels':Image.fromarray(np.full((2,2,3),255,np.uint8)).save(image)
    else:receipt['views']=[];receipt['proof']['jobs']=0
    write(path,receipt)
    with pytest.raises(ValueError):release._supported_render_images({'batch':path},['batch'],scoring,case)


def test_calibration_validation_cache_is_local_to_one_evidence_check(tmp_path,monkeypatch):
    manifest,scoring,paths=measured_fixture(tmp_path,monkeypatch)
    captured=[];rendered=[]
    def capture(path,case):captured.append(path);return release.read(path)
    def images(paths,names,*args):rendered.append(tuple(names));return {}
    monkeypatch.setattr(release,'_supported_capture',capture)
    monkeypatch.setattr(release,'_supported_render_images',images)
    rows=[dict(component=k,scores='scores',capture='capture',baseline_scores='baseline_scores',
        baseline_capture='baseline_capture',render_batches=['image'],baseline_render_batches=['repeat_image']) for k in scoring['weights']]
    plan=dict(metric_version=scoring['version'],rationale='fixed scales',limitations=[])
    for expected in (2,4):
        release._supported_calibration(manifest,scoring,dict(controls=rows),paths,plan)
        assert len(captured)==len(rendered)==expected
