"""Rigid scoring must follow the continuous world scene, not a mesh's local frame.

These tests do not fit an alignment. Reparameterizations are constructed exactly,
and real world errors must remain visible after the metric-frame change.
"""
from copy import deepcopy
import json
import math

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from caesrbench.domains.animation_capture import asset_digest
from caesrbench.domains.animated_scene import evaluate_animation, interpolate, rotation
from caesrbench.tasks.d2_reconstruction.evaluation import (
    InvalidCaseError, anchored_geometry_metrics, evaluate,
)
from caesrbench.tasks.d2_reconstruction.rigid_frames import (
    anchor_geometry, anchor_quaternion, centroid_position, matrix_quaternion,
    relative_quaternion, surface_centroid,
)
from caesrbench.tasks.d2_reconstruction.synthetic import prepare_case


@pytest.fixture
def case(tmp_path):
    root=prepare_case(tmp_path/'case',resolution=24, renderer='cpu-triangle-fixture-v1')
    private=root/'private/scoring.json';public=root/'public/scoring_policy.json'
    policy={'version':'anchor-world-centroid-v1','anchors':{'t0':0.,'t1':0.,'t2':0.},
            'anchor_outside_prediction':'clamp_orientation_only',
            'geometry':'centered-world-oriented-at-anchor',
            'position':'world-surface-centroid','orientation':'relative-world-rotation'}
    for path in (private,public):
        data=json.loads(path.read_text());data['rigid_frame_policy']=policy
        path.write_text(json.dumps(data)+'\n')
    # Explicitly use the public first-exposure fallback for this test fixture.
    (root/'public/target_identities.json').write_text('[]\n')
    oracle=json.loads((root/'private/reference_submission.json').read_text())
    return root,oracle


def rehash(submission):
    for asset in submission['assets'].values():asset['sha256']=asset_digest(asset)
    for binding in submission['animation']['bindings']:
        binding['asset_sha256']=submission['assets'][binding['asset_id']]['sha256']


def change_local_rotation(submission, aid, matrix):
    asset=submission['assets'][aid]
    for mesh in asset['scene']['meshes']:
        mesh['vertices']=(np.asarray(mesh['vertices'])@matrix.T).tolist()
        mesh['normals']=(np.asarray(mesh['normals'])@matrix.T).tolist()
    for binding in submission['animation']['bindings']:
        if binding['asset_id']==aid:
            binding['quaternions']=[matrix_quaternion(rotation(q)@matrix.T) for q in binding['quaternions']]
    rehash(submission)


def test_equivalent_local_rotations_preserve_world_scene_and_scores(case):
    root,oracle=case
    changed=deepcopy(oracle)
    # Exact axis permutation preserves the asymmetric mover's canonical bbox.
    change_local_rotation(changed,'a0',np.array([[0.,-1,0],[1,0,0],[0,0,1]]))
    # A centrally symmetric stationary cuboid stays bbox-centred under arbitrary Q.
    change_local_rotation(changed,'a1',Rotation.from_rotvec([.31,-.22,.41]).as_matrix())
    for time in [.0,.13,.48,1.13,1.8,2.]:
        before=evaluate_animation(oracle['animation'],oracle['assets'],time)['targets']
        after=evaluate_animation(changed['animation'],changed['assets'],time)['targets']
        for tid in before:
            np.testing.assert_allclose(after[tid]['vertices'],before[tid]['vertices'],atol=2e-12)
    baseline=evaluate(oracle,root);result=evaluate(changed,root)
    assert result['metric_version']=='d2-joint-reconstruction-metrics-v3'
    for component in ['geometry','motion','temporal']:
        assert result['components'][component]['score']==pytest.approx(baseline['components'][component]['score'],abs=1e-10)
    # Flat RGB quantization can differ by one level after equivalent floating
    # transforms; physical metrics above must be substantially stricter.
    assert result['overall_score']==pytest.approx(baseline['overall_score'],abs=.01)


def test_true_world_offset_is_not_aligned_away(case):
    root,sub=case
    for binding in sub['animation']['bindings']:
        for position in binding['translations']:position[0]+=.2
    result=evaluate(sub,root)
    assert result['components']['geometry']['score']==pytest.approx(1)
    assert result['components']['motion']['score']<.8
    assert result['components']['temporal']['score']==pytest.approx(1)
    assert result['overall_score']<90


def test_initial_world_orientation_is_geometry_error_not_relative_spin(case):
    root,sub=case
    # Static target has a centred symmetric surface, so its world centroid and
    # relative rotation remain unchanged. Its physical anchor orientation differs.
    binding=next(b for b in sub['animation']['bindings'] if b['target_id']=='t1')
    binding['quaternions']=[[math.cos(math.pi/8),0,0,math.sin(math.pi/8)]]*2
    result=evaluate(sub,root)
    assert result['components']['geometry']['score']<1-1e-5
    assert result['components']['motion']['score']==pytest.approx(1)
    assert result['components']['temporal']['score']==pytest.approx(1)


def test_spin_error_keeps_anchor_geometry_but_loses_motion_credit(case):
    root,sub=case
    binding=next(b for b in sub['animation']['bindings'] if b['target_id']=='t1')
    binding['quaternions']=[[1,0,0,0],[math.cos(.6),0,0,math.sin(.6)]]
    result=evaluate(sub,root)
    assert result['components']['geometry']['score']==pytest.approx(1)
    assert result['components']['motion']['score']<1-1e-4
    assert result['components']['temporal']['score']<1-1e-4


def test_time_shift_is_not_removed_by_anchor_normalization(case):
    root,sub=case
    binding=sub['animation']['bindings'][0]
    original=deepcopy(binding)
    times=json.loads((root/'public/scene_contract.json').read_text())['public_times']
    shifted=[interpolate(original,min(2.,t+.2)) for t in times]
    binding['times']=times
    binding['translations']=[list(p) for p,q,j in shifted]
    binding['quaternions']=[list(q) for p,q,j in shifted]
    result=evaluate(sub,root)
    assert result['components']['geometry']['score']==pytest.approx(1)
    assert result['components']['motion']['score']<.99
    assert result['components']['temporal']['score']<.99


def test_planar_retessellation_preserves_centroid_geometry_and_motion(case):
    root,sub=case
    scene=sub['assets']['a0']['scene']
    before=surface_centroid(scene)
    for mesh in scene['meshes']:
        triangles,materials,normals=[],[],[]
        for face,material,normal in zip(mesh['triangles'],mesh['materials'],mesh['normals']):
            center=np.asarray([mesh['vertices'][i] for i in face]).mean(axis=0)
            k=len(mesh['vertices']);mesh['vertices'].append(center.tolist())
            for a,b in zip(face,face[1:]+face[:1]):
                triangles.append([a,b,k]);materials.append(material);normals.append(deepcopy(normal))
        mesh['triangles']=triangles;mesh['materials']=materials;mesh['normals']=normals
    np.testing.assert_allclose(surface_centroid(scene),before,atol=1e-14)
    rehash(sub)
    result=evaluate(sub,root)
    for component in ['geometry','motion','temporal']:
        assert result['components'][component]['score']==pytest.approx(1,abs=1e-10)


def test_symmetric_anchor_flip_is_not_a_physical_error(case):
    root,sub=case
    binding=next(b for b in sub['animation']['bindings'] if b['target_id']=='t1')
    binding['quaternions']=[[0,0,0,1]]*2
    result=evaluate(sub,root)
    for component in ['geometry','motion','temporal']:
        assert result['components'][component]['score']==pytest.approx(1,abs=1e-10)


def test_anchor_is_disclosed_and_not_optimized_per_submission(case):
    root,sub=case
    path=root/'public/scoring_policy.json';policy=json.loads(path.read_text())
    policy['rigid_frame_policy']['anchors']['t0']=.25
    path.write_text(json.dumps(policy))
    with pytest.raises(InvalidCaseError,match='frame policy'):
        evaluate(sub,root)


def test_missing_binding_is_zero_geometry_and_anchor_clamps_orientation_only(case):
    _,sub=case
    asset=sub['assets']['a0'];binding=sub['animation']['bindings'][0]
    missing=anchored_geometry_metrics(asset,asset,None,binding,0.)
    assert missing['available'] is True and missing['score']==0
    partial=deepcopy(binding)
    partial['times']=[.5,1.5]
    partial['translations']=[[.2,.3,.4],[.6,.7,.8]]
    partial['quaternions']=[[1,0,0,0],[math.cos(.4),0,0,math.sin(.4)]]
    assert anchor_quaternion(partial,0.)==[1,0,0,0]
    with pytest.raises(ValueError,match='outside'):
        centroid_position(partial,[0,0,0],0.)
    # Presence holes do not redefine the coordinate anchor; they are scored
    # separately. Both endpoint-clamped and in-domain anchors are deterministic.
    partial['active_intervals']=[[.5,.6],[1.4,1.5]]
    np.testing.assert_allclose(rotation(anchor_quaternion(partial,1.)),rotation(interpolate(partial,1.)[1]),atol=1e-12)


def test_shifted_keyframe_origins_do_not_fake_continuous_equivalence():
    # A rotating scene's exact inverse origin compensation is -R(t)d. Linear
    # interpolation of its compensated endpoints is generally a different curve.
    d=np.array([.1,0,0])
    r0=np.eye(3);r1=Rotation.from_euler('z',math.pi/2).as_matrix()
    rm=Rotation.from_euler('z',math.pi/4).as_matrix()
    compensated_endpoints_mid=-(r0@d+r1@d)/2
    actual_mid=compensated_endpoints_mid+rm@d
    assert np.linalg.norm(actual_mid)>.02
    np.testing.assert_allclose(-rm@d+rm@d,np.zeros(3),atol=1e-15)


def test_centroid_velocity_contains_rotation_of_asymmetric_surface(case):
    _,sub=case
    center=surface_centroid(sub['assets']['a0']['scene'])
    binding=deepcopy(sub['animation']['bindings'][0])
    binding['times']=[0.,2.]
    binding['translations']=[[0,0,0],[0,0,0]]
    binding['quaternions']=[[1,0,0,0],[math.cos(.5),0,0,math.sin(.5)]]
    time=1.;epsilon=1e-5
    velocity=(np.asarray(centroid_position(binding,center,time+epsilon))-
              np.asarray(centroid_position(binding,center,time-epsilon)))/(2*epsilon)
    rotated_center=rotation(interpolate(binding,time)[1])@center
    analytic=np.cross([0,0,.5],rotated_center)
    assert np.linalg.norm(analytic)>1e-5
    np.testing.assert_allclose(velocity,analytic,atol=1e-10)


def test_helpers_preserve_full_local_rigid_gauge_when_curve_is_equivalent(case):
    # Constant world orientation makes inverse local-origin compensation linear,
    # so this full SE(3) reparameterization really does preserve every time.
    # Helpers are checked directly; public canonical-centre bounds remain a
    # separate submission constraint and need not admit this shifted local mesh.
    _,sub=case
    scene=sub['assets']['a0']['scene'];changed=deepcopy(scene)
    local=Rotation.from_rotvec([.23,-.19,.31]).as_matrix()
    world=Rotation.from_rotvec([-.12,.24,.34]).as_matrix()
    shift=np.array([.3,-.2,.1])
    for mesh in changed['meshes']:
        mesh['vertices']=(np.asarray(mesh['vertices'])@local.T+shift).tolist()
        mesh['normals']=(np.asarray(mesh['normals'])@local.T).tolist()
    binding={'times':[0.,2.],'translations':[[1,2,3],[2,3,4]],
             'quaternions':[matrix_quaternion(world)]*2,'joints':{}}
    changed_binding=deepcopy(binding)
    changed_world=world@local.T
    changed_binding['quaternions']=[matrix_quaternion(changed_world)]*2
    changed_binding['translations']=[(np.asarray(p)-changed_world@shift).tolist() for p in binding['translations']]
    before=anchor_geometry(scene,anchor_quaternion(binding,0.))
    after=anchor_geometry(changed,anchor_quaternion(changed_binding,0.))
    np.testing.assert_allclose(after['meshes'][0]['vertices'],before['meshes'][0]['vertices'],atol=1e-12)
    for time in [0.,.21,.93,1.72,2.]:
        np.testing.assert_allclose(centroid_position(changed_binding,surface_centroid(changed),time),
                                   centroid_position(binding,surface_centroid(scene),time),atol=1e-12)
        np.testing.assert_allclose(rotation(relative_quaternion(changed_binding,time,0.)),
                                   rotation(relative_quaternion(binding,time,0.)),atol=1e-12)
