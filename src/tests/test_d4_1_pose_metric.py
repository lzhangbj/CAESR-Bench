"""Behavioral qualification for the versioned center/facing/up trajectory metric."""
import copy

import numpy as np
import pytest
import trimesh
from scipy.spatial.transform import Rotation

from caesrbench.tasks.d4_1_rigid_collision.pose_config import build_pose_config, audit_symmetries
from caesrbench.tasks.d4_1_rigid_collision.score import PoseScorer, make_scorer


@pytest.fixture
def setup(tmp_path):
    mesh=trimesh.creation.box(extents=[1,2,3])
    mesh.export(tmp_path/'box.obj')
    body=dict(object_id='body_000',visual_mesh='box.obj',scale=1.,shape='test_asymmetric',com_local_m=[0.,0.,0.])
    scene=dict(bodies=[body],engine=dict(fixedTimeStep=1/240))
    config=build_pose_config(scene,tmp_path)
    state=dict(time_s=1/24,bodies=[dict(object_id='body_000',position_m=[0.,0.,0.],
               quaternion_xyzw=[0.,0.,0.,1.],linear_velocity_m_s=[0.,0.,0.],angular_velocity_rad_s=[0.,0.,0.])])
    return tmp_path,scene,config,state


def evaluate(setup,prediction):
    root,scene,config,state=setup
    return PoseScorer(scene,root,config).score([state],[prediction],[1/24])


def test_identity_and_quaternion_sign(setup):
    pred=copy.deepcopy(setup[3]);pred['bodies'][0]['quaternion_xyzw']=[0.,0.,0.,-1.]
    result=evaluate(setup,pred)
    assert result['score']==100
    assert result['component_scores']==dict(position=100,facing=100,up=100)
    assert result['per_body']['body_000']['score']==100


def test_position_half_credit_and_units(setup):
    pred=copy.deepcopy(setup[3]);pred['bodies'][0]['position_m'][0]=float(.05*np.sqrt(14))
    result=evaluate(setup,pred)
    assert result['component_scores']['position']==pytest.approx(50)
    assert result['score']==pytest.approx(75)


def test_facing_half_credit(setup):
    pred=copy.deepcopy(setup[3]);pred['bodies'][0]['quaternion_xyzw']=Rotation.from_euler('z',15,degrees=True).as_quat().tolist()
    result=evaluate(setup,pred)
    assert result['component_scores']==pytest.approx(dict(position=100,facing=50,up=100))
    assert result['score']==pytest.approx(87.5)


def test_roll_is_measured_by_up(setup):
    pred=copy.deepcopy(setup[3]);pred['bodies'][0]['quaternion_xyzw']=Rotation.from_euler('x',15,degrees=True).as_quat().tolist()
    result=evaluate(setup,pred)
    assert result['component_scores']==pytest.approx(dict(position=100,facing=100,up=50))
    assert result['score']==pytest.approx(87.5)


def test_declared_symmetry_and_joint_selection(setup):
    root,scene,config,state=setup
    symmetry=[0.,1.,0.,0.]
    frame=config['objects']['body_000']; frame['symmetry_quaternions_xyzw'].append(symmetry)
    frame['symmetry_audit']['candidates'].append(dict(quaternion_xyzw=symmetry,accepted=True,max_error_local_m=0.))
    pred=copy.deepcopy(state);pred['bodies'][0]['quaternion_xyzw']=symmetry
    assert evaluate(setup,pred)['score']==100
    # One symmetry preserves facing, the other preserves up. They cannot be mixed.
    pred['bodies'][0]['quaternion_xyzw']=[1.,0.,0.,0.]
    result=evaluate(setup,pred)
    assert result['score']==pytest.approx(75)
    assert sum(result['component_scores'][key] for key in ['facing','up'])==pytest.approx(100)
    # Identity is first and wins the exact joint-score tie.
    assert result['component_scores']['facing']==100


def test_center_of_mass_is_transformed(setup):
    root,scene,_,state=setup
    scene['bodies'][0]['com_local_m']=[.2,0.,0.]
    config=build_pose_config(scene,root)
    pred=copy.deepcopy(state);pred['bodies'][0]['quaternion_xyzw']=[0.,0.,1.,0.]
    pred['bodies'][0]['position_m']=[.4,0.,0.]
    result=PoseScorer(scene,root,config).score([state],[pred],[1/24])
    assert result['component_scores']['position']==100


@pytest.mark.parametrize('kind',['missing','duplicate','unknown','wrong_time','nan_velocity','bad_quaternion','missing_frame'])
def test_invalid_outputs_zero_fixed_denominator(setup,kind):
    pred=copy.deepcopy(setup[3])
    if kind=='missing':pred['bodies']=[]
    elif kind=='duplicate':pred['bodies']*=2
    elif kind=='unknown':pred['bodies'][0]['object_id']='other'
    elif kind=='wrong_time':pred['time_s']=2/24
    elif kind=='nan_velocity':pred['bodies'][0]['linear_velocity_m_s'][0]=float('nan')
    elif kind=='bad_quaternion':pred['bodies'][0]['quaternion_xyzw']=[0.,0.,0.,2.]
    elif kind=='missing_frame':pred=None
    result=evaluate(setup,pred)
    assert result['score']==0
    assert result['component_scores']==dict(position=0,facing=0,up=0)


def test_partial_trajectory_keeps_time_denominator(setup):
    root,scene,config,state=setup
    second=copy.deepcopy(state);second['time_s']=2/24
    result=PoseScorer(scene,root,config).score([state,second],[state],[1/24,2/24])
    assert result['score']==50
    assert result['component_scores']==dict(position=50,facing=50,up=50)


def test_partial_inventory_keeps_object_denominator(setup):
    root,scene,_,state=setup
    body=copy.deepcopy(scene['bodies'][0]);body['object_id']='body_001';scene['bodies'].append(body)
    state=copy.deepcopy(state);other=copy.deepcopy(state['bodies'][0]);other['object_id']='body_001';state['bodies'].append(other)
    pred=copy.deepcopy(state);pred['bodies'].pop()
    config=build_pose_config(scene,root)
    result=PoseScorer(scene,root,config).score([state],[pred],[1/24])
    assert result['score']==50
    assert result['per_body']['body_000']['score']==100
    assert result['per_body']['body_001']['score']==0


@pytest.mark.parametrize('fault',['weights','tolerance','axis','diagonal','com','symmetry','mesh'])
def test_bad_maintainer_contract_rejected(setup,fault):
    root,scene,config,state=setup; frame=config['objects']['body_000']
    if fault=='weights':config['weights']['position']=.75
    elif fault=='tolerance':config['orientation_half_credit_degrees']=90
    elif fault=='axis':frame['up_local']=[1.,0.,0.]
    elif fault=='diagonal':frame['bounding_box_diagonal_m']=100
    elif fault=='com':frame['center_of_mass_local_m']=[1.,0.,0.]
    elif fault=='symmetry':frame['symmetry_quaternions_xyzw'].append([0.,0.,1.,0.])
    elif fault=='mesh':frame['visual_mesh_sha256']='not-the-mesh'
    with pytest.raises(ValueError):PoseScorer(scene,root,config)


def test_finite_symmetry_mesh_audit_rejects_false_candidates():
    cube=trimesh.creation.box(extents=[1,1,1]);box=trimesh.creation.box(extents=[1,2,3])
    cube_sym,cube_audit=audit_symmetries(cube,'sponge')
    box_sym,box_audit=audit_symmetries(box,'sponge')
    assert len(cube_sym)==24
    assert len(box_sym)==4
    assert any(not c['accepted'] for c in box_audit['candidates'])
    cylinder=trimesh.creation.cylinder(radius=.5,height=1,sections=8)
    cyl_sym,_=audit_symmetries(cylinder,'cylinder')
    assert len(cyl_sym)==16 # Eight finite rotations plus axis flips; not a continuum.


def test_factory_rejects_obsolete_or_unspecified_metrics(setup):
    root,scene,config,state=setup
    assert isinstance(make_scorer(scene,root,config),PoseScorer)
    with pytest.raises(ValueError):make_scorer(scene,root,dict(alpha=.05,samples_per_body=8))
    with pytest.raises(ValueError):make_scorer(scene,root,config,samples=2048)
    with pytest.raises(ValueError):make_scorer(scene,root,dict(metric_version='unexpected'))
