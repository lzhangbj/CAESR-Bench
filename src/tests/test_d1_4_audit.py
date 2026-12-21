import hashlib
import json

import numpy as np
import pytest

from caesrbench.tasks.d1_4_multi_human.audit import (
    canonical_smpl_height, contact_seam_audit, mask_consistency,
    forward_original_smpl, controlled_surface_mapping_audit,
    qualify_canonical_scale,
)


def test_contact_seam_area_and_radius_sensitivity():
    vertices = np.array([[0., 0, 0], [1., 0, 0], [0, 1., 0],
                         [-1., 0, 0], [0, -1., 0], [3., 0, 0], [4., 0, 0], [3., 1, 0]])
    faces = np.array([[0, 1, 2], [0, 3, 4], [5, 6, 7]])
    report = contact_seam_audit(vertices, faces, [0, 1, 0], radii=(.1, 4.))
    assert report['shared_boundary_vertices'] == 1
    assert report['qualification'] is False
    assert report['people'][0]['surface_area_m2'] == 1
    assert report['people'][0]['sensitivity'][0]['excluded_area_fraction'] == .5
    assert report['people'][0]['sensitivity'][1]['excluded_area_fraction'] == 1
    permuted = contact_seam_audit(vertices, faces, [1, 0, 1], radii=(.1, 4.))
    assert permuted['people'][1]['sensitivity'] == report['people'][0]['sensitivity']


def test_disconnected_surfaces_do_not_fabricate_contact():
    v = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, .001], [1, 0, .001], [0, 1, .001]])
    report = contact_seam_audit(v, np.array([[0, 1, 2], [3, 4, 5]]), [0, 1])
    assert report['shared_boundary_vertices'] == 0
    assert report['people'][0]['sensitivity'][0]['excluded_area_fraction'] == 0
    assert 'disconnected_contact_not_detected' in report['limitations']


def test_mask_overlap_and_incomplete_union_are_explicit():
    report = mask_consistency([[1, 1, 0]], [[0, 1, 1]], [[1, 1, 0]])
    assert report['overlap_pixels'] == 1
    assert report['union_disagreement_pixels'] == 1
    assert report['overlap_per_union'] == .5
    with pytest.raises(ValueError):
        mask_consistency([[1]], [[1, 1]], [[1]])


def test_canonical_height_uses_original_shape_basis_and_ignores_source_pose(tmp_path):
    # Exact controlled model: first coefficient stretches the top by 10cm.
    template = np.zeros((6890, 3)); template[1, 1] = 1.7
    basis = np.zeros((6890, 3, 10)); basis[1, 1, 0] = .1
    path = tmp_path/'original_smpl.npz'
    np.savez(path, v_template=template, shapedirs=basis)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    betas = np.zeros((2, 10)); betas[1, 0] = 2
    first = canonical_smpl_height(path, betas, expected_sha256=digest)
    assert np.allclose(first['heights_m'], [1.7, 1.9])
    assert first['mean_height_m'] == pytest.approx(1.8)
    # Posed source extrema do not enter this API; arbitrary pose/translation
    # changes to a capture cannot change canonical height for a fixed shape.
    assert canonical_smpl_height(path, betas.copy(), expected_sha256=digest) == first
    with pytest.raises(ValueError, match='hash'):
        canonical_smpl_height(path, betas, expected_sha256='0'*64)
    with pytest.raises(ValueError, match='shape'):
        canonical_smpl_height(path, np.zeros((2, 11)), expected_sha256=digest)


def test_canonical_height_rejects_smplx_basis_even_with_matching_hash(tmp_path):
    path = tmp_path/'wrong_family.npz'
    np.savez(path, v_template=np.zeros((10475, 3)), shapedirs=np.zeros((10475, 3, 10)))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match='shape'):
        canonical_smpl_height(path, np.zeros((1, 10)), expected_sha256=digest)


def test_original_smpl_root_rotation_and_translation_preserve_canonical_shape():
    template=np.zeros((6890,3));template[:,1]=np.linspace(0,1.7,6890)
    regressor=np.zeros((24,6890));regressor[:,0]=1
    weights=np.zeros((6890,24));weights[:,0]=1
    model=dict(v_template=template,shapedirs=np.zeros((6890,3,10)),
        posedirs=np.zeros((207,20670)),J_regressor=regressor,
        weights=weights,kintree_table=np.zeros((2,24),dtype=np.uint32))
    vertices,joints=forward_original_smpl(model,np.zeros(10),[0,0,np.pi/2],np.zeros(69),[3,4,5])
    assert np.allclose(vertices[:,0],3-template[:,1])
    assert np.allclose(vertices[:,1:],[[4,5]])
    assert np.allclose(joints,[[3,4,5]])


def test_surface_fit_does_not_optimize_held_out_joint_errors():
    # Altering only the target joint regressor cannot change the surface fit.
    template=np.column_stack([np.arange(30)*.1,np.zeros(30),np.zeros(30)])
    basis=np.zeros((30,3,10));basis[:,1,0]=.01
    weights=np.zeros((30,24));weights[:,0]=1
    regressor=np.eye(24,30)
    source=dict(v_template=template,shapedirs=basis,weights=weights,J_regressor=regressor)
    target={**source,'J_regressor':regressor.copy()}
    first=controlled_surface_mapping_audit(source,target,np.zeros((1,10)),iterations=2)
    target['J_regressor'][1]=np.eye(1,30,4)[0]
    second=controlled_surface_mapping_audit(source,target,np.zeros((1,10)),iterations=2)
    assert first['people'][0]['surface_fit_mean_vertex_distance_mm'] == 0
    assert second['people'][0]['surface_fit_mean_vertex_distance_mm'] == 0
    assert second['people'][0]['common_joint_mean_discrepancy_mm'] > 0
    assert second['evaluation_joints_used_in_fit'] is False
    assert second['mapping_qualified'] is False


def test_canonical_qualification_requires_source_pose_parity(tmp_path):
    private=tmp_path/'private';source=private/'source';(source/'smpl').mkdir(parents=True)
    template=np.zeros((6890,3));template[:,1]=np.linspace(0,1.7,6890)
    regressor=np.zeros((24,6890));regressor[:,0]=1
    weights=np.zeros((6890,24));weights[:,0]=1
    model_path=tmp_path/'model.npz'
    np.savez_compressed(model_path,v_template=template,shapedirs=np.zeros((6890,3,10)),
        posedirs=np.zeros((207,20670)),J_regressor=regressor,weights=weights,
        kintree_table=np.zeros((2,24),dtype=np.uint32))
    digest=hashlib.sha256(model_path.read_bytes()).hexdigest()
    np.savez(source/'meta.npz',genders=np.array(['male','male']))
    fit=dict(betas=np.zeros((2,10)),global_orient=np.zeros((2,3)),body_pose=np.zeros((2,69)),
             transl=np.zeros((2,3)),verts=np.stack([template,template]),joints_3d=np.zeros((2,24,3)))
    np.savez(source/'smpl/000001.npz',**fit)
    ref=private/'reference.json'
    ref.write_text(json.dumps(dict(cameras={'inputs':[dict(source_frame=1)],'hidden':[]},
        blockers=['canonical_body_height_not_available','other_pending'],scientific_admission=False)))
    with pytest.raises(ValueError,match='gender'):
        qualify_canonical_scale(tmp_path,model_path,expected_sha256=digest,model_gender='female')
    report=qualify_canonical_scale(tmp_path,model_path,expected_sha256=digest,model_gender='male')
    assert report['mean_height_m']==pytest.approx(1.7)
    updated=json.loads(ref.read_text())
    assert updated['blockers']==['other_pending'] and updated['scientific_admission'] is False
    assert np.allclose(updated['distance_bands'],[.00425,.0085,.017])
    previous=ref.read_bytes();fit['verts'][0,0,0]=.001
    np.savez(source/'smpl/000001.npz',**fit)
    with pytest.raises(ValueError,match='reproduce'):
        qualify_canonical_scale(tmp_path,model_path,expected_sha256=digest,model_gender='male')
    assert ref.read_bytes()==previous
