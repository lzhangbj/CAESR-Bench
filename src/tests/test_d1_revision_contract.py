"""Behavior checks for the D1 public contract and geometry-aligned camera revision."""
import copy
import json
from pathlib import Path

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from caesrbench.domains.blend_submission import read_scene_metadata
from caesrbench.domains.human_schema import default_record, load_artifact, SCHEMA_VERSION, MODEL_RELEASE, IMPLEMENTATION
from caesrbench.tasks.d1_common.camera_metrics import measure_cameras
from caesrbench.tasks.d1_5_street.registration import align_geometry
from caesrbench.tasks.d1_1_primitive_scene.geometry_alignment import apply


def camera(name='a'):
    return dict(id=name, fx=400., fy=400., cx=256., cy=256., skew=0.,
                distortion=[0.]*5, world_from_camera=np.eye(4).tolist())


def test_large_valid_control_files_share_task_total(tmp_path):
    meta=dict(version='d1-blend-scene-v1', scene='Scene', cameras={'a':{'object':'Camera'}})
    (tmp_path/'scene.json').write_text(json.dumps(meta)+' '*(9*1024**2))
    assert read_scene_metadata(tmp_path)==meta
    body=dict(schema_version=SCHEMA_VERSION,model_release=MODEL_RELEASE,implementation=IMPLEMENTATION,
              bodies=[default_record(str(i)) for i in range(33)])
    p=tmp_path/'bodies.json';p.write_text(json.dumps(body)+' '*(3*1024**2))
    assert len(load_artifact(p)['bodies'])==33
    with pytest.raises(ValueError,match='allowance'):
        read_scene_metadata(tmp_path,package_bytes=1024)


@pytest.mark.parametrize('task',['D1.2','D1.3','D1.4','D1.5'])
def test_public_bundle_has_instructions_and_no_scoring(task,tmp_path):
    from caesrbench.runtime.d1_stages import install_interface, validate_installed_interface
    (tmp_path/'interface').mkdir()
    (tmp_path/'interface/SCORING.md').write_text('old metric')
    (tmp_path/'interface/STATUS.md').write_text('old status')
    (tmp_path/'TASK.md').write_text('old multiplicative score')
    install_interface(tmp_path,task)
    validate_installed_interface(tmp_path,task)
    assert not (tmp_path/'interface/SCORING.md').exists()
    assert not (tmp_path/'interface/STATUS.md').exists()
    assert (tmp_path/'interface/README.md').is_file()
    assert (tmp_path/'interface/minimal_scene.py').is_file()
    text='\n'.join(p.read_text() for p in tmp_path.rglob('*.md'))
    for old in ['SCORING.md','STATUS.md','0.35G','0.50 Geometry','multiplicative','exp(-']:
        assert old not in text
    assert 'explicit' in text.lower()


def test_camera_measurement_uses_geometry_transform_and_ids():
    targets=[camera('b'),camera('a')];targets[1]['world_from_camera'][0][3]=2.
    r=Rotation.from_euler('xyz',[.2,-.4,.7]).as_matrix();t=np.array([3.,-2.,1.]);scale=2.5
    estimates=copy.deepcopy(targets[::-1])
    for c in estimates:
        pose=np.array(c['world_from_camera']);pose[:3,:3]=r.T@pose[:3,:3];pose[:3,3]=r.T@(pose[:3,3]-t)/scale
        c['world_from_camera']=pose.tolist()
    transform=dict(rotation=r.tolist(),translation=t.tolist(),scale=scale)
    rows=measure_cameras(estimates,targets,transform,10.)
    assert [row['id'] for row in rows]==['b','a']
    assert max(row['center_error_normalized'] for row in rows)<1e-12
    assert max(row['rotation_degrees'] for row in rows)<1e-5
    estimates[0]['fx']+=40
    estimates[0]['cx']+=5.12
    estimates[0]['distortion'][0]=.01
    estimates[0]['world_from_camera'][0][3]+=.4
    row=measure_cameras(estimates,targets,transform,10.)[1]
    assert row['center_error_normalized']==pytest.approx(.1)
    assert row['focal_relative_error']==pytest.approx(.05)
    assert row['intrinsics_error_normalized']['cx']==pytest.approx(.01)
    assert row['distortion_error'][0]==.01
    with pytest.raises(ValueError,match='inventory'):
        measure_cameras(estimates[:1],targets,transform,10.)


def test_forest_registration_is_geometry_only_and_proper():
    rng=np.random.default_rng(7)
    target=np.concatenate([rng.normal(size=(150,3))*[3,1,.2],rng.normal(size=(150,3))*[.2,.3,2]+[2,1,2],rng.normal(size=(150,3))*.4+[-3,-2,1]])
    labels=np.repeat([0,1,2],150)
    r=Rotation.from_euler('xyz',[.3,.2,.7]).as_matrix();t=np.array([4.,-2.,1.]);scale=1.7
    source=(target-t)@r/scale
    alignment=align_geometry(source,target,labels,np.linalg.norm(np.ptp(target,axis=0)))
    assert alignment['uses_estimated_cameras'] is False
    assert alignment['uses_hidden_images'] is False
    assert np.linalg.det(alignment['rotation'])==pytest.approx(1.)
    assert alignment['scale']>0
    assert np.max(np.linalg.norm(apply(source,alignment)-target,axis=1))<1e-6


def test_same_model_body_reference_retains_original_diagnostic(monkeypatch):
    from caesrbench.tasks.d1_4_multi_human import evaluation
    from caesrbench.domains import smplx_numpy
    joints=np.zeros((24,3))
    vertices=np.array([[0.,0.,0.],[1.,0.,0.],[0.,1.,0.]])
    artifact=dict(bodies=[dict(model_id='male')],model_release=MODEL_RELEASE)
    monkeypatch.setattr(evaluation,'validate_human',lambda *a,**kw:artifact)
    monkeypatch.setattr(smplx_numpy,'_load_model',lambda *a:None)
    monkeypatch.setattr(evaluation,'regenerate_bodies',lambda *a:[dict(person_id='p',joints=joints,vertices=vertices)])
    capture=dict(meshes=[dict(vertices=vertices.tolist(),triangles=[[0,1,2]])],human=dict(mesh_person_ids=['p']))
    reference=dict(smplx_reference_joints=joints[None],smpl_joints=joints[None]+.02)
    metadata=dict(normalization_scale=1.8,body_reference_policy=dict(version='d1.4-smplx-surface-reference-v2'))
    alignment=dict(rotation=np.eye(3).tolist(),translation=[0.,0.,0.],scale=1.)
    report=evaluation.body_diagnostics(capture,reference,metadata,alignment,'unused-pinned-model-path')
    assert report['artifact_success']==1
    assert report['aggregate_body_score']==pytest.approx(1.)
    assert report['original_smpl_diagnostics']['aggregate_body_score']<1
    assert report['original_smpl_diagnostics']['diagnostic_mean_common_joint_error_mm']>0
    broken=dict(reference,smplx_reference_joints=np.zeros((1,3)))
    with pytest.raises(ValueError,match='private'):
        evaluation.body_diagnostics(capture,broken,metadata,alignment,'unused-pinned-model-path')
