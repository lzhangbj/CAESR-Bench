"""Metamorphic scoring qualification; no scientific score calibration implied."""
import copy
import json
import time
from pathlib import Path
import numpy as np
import pytest
from caesrbench.domains.mesh_scene import parse_capture
from caesrbench.tasks.d1_common.geometry import arrays,sample,Surface
from caesrbench.tasks.d1_common.evaluation import evaluate


def fixture(root,symmetric=False):
    vertices=np.array([[0,0,0],[2,0,0],[0,1,0],[.2,.3,1.4]],float)
    if symmetric:vertices=np.array([[1,1,1],[1,-1,-1],[-1,1,-1],[-1,-1,1]],float)
    faces=np.array([[0,2,1],[0,1,3],[1,2,3],[2,0,3]])
    tri=vertices[faces];normals=np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0]);normals/=np.linalg.norm(normals,axis=1)[:,None]
    camera=dict(id='a',fx=300.,fy=300.,cx=160.,cy=90.,skew=0.,distortion=[0.]*5,world_from_camera=np.eye(4).tolist())
    scene=dict(version='mesh-capture-v2-dev',meshes=[dict(vertices=vertices.tolist(),triangles=faces.tolist(),materials=[0]*4,normals=np.repeat(normals[:,None,:],3,axis=1).tolist(),uvs=None)],materials=[dict(color=[.5]*3,roughness=.5,metallic=0.,texture=None)],textures=[],lights=[],environment=dict(color=[.5]*3,strength=1.),cameras=[camera])
    root=Path(root);(root/'public').mkdir(parents=True);(root/'private').mkdir()
    np.savez(root/'private/reference.npz',points=sample(vertices,faces,4096),vertices=vertices,triangles=faces)
    (root/'private/reference.json').write_text(json.dumps(dict(task_id='D1.2',reference_kind='mesh',distance_bands=[.01,.03,.1],normalization_scale=3.,cameras=dict(inputs=[camera],hidden=[]))))
    (root/'public/observations.json').write_text('[{"id":"a"}]')
    (root/'public/task_profile.json').write_text(json.dumps(dict(task_id='D1.2',shared_intrinsics=False,image_sizes={'a':[320,180]})))
    return scene


def test_global_similarity_and_camera_independence(tmp_path):
    s=fixture(tmp_path);base=evaluate(s,tmp_path,sample_count=256)
    other=copy.deepcopy(s)
    # A proper cyclic-axis rotation, scale and translation preserve geometry.
    r=np.array([[0,1,0],[0,0,1],[1,0,0]],float)
    for m in other['meshes']:
        m['vertices']=(np.asarray(m['vertices'])@r.T*2.7+[4,-7,2]).tolist()
        m['normals']=(np.asarray(m['normals'])@r.T).tolist()
    changed=evaluate(other,tmp_path,sample_count=256)
    assert changed['geometry_diagnostic']>.98
    assert abs(base['geometry_diagnostic']-changed['geometry_diagnostic'])<.01
    other['cameras'][0]['world_from_camera'][0][3]=100
    camera=evaluate(other,tmp_path,sample_count=256)
    assert camera['geometry_diagnostic']==changed['geometry_diagnostic']
    assert camera['camera_diagnostics']!=changed['camera_diagnostics']
    assert camera['primary_score'] is None and not camera['scientific_admission']


def test_mesh_partition_does_not_improve_union_score(tmp_path):
    s=fixture(tmp_path);base=evaluate(s,tmp_path,sample_count=256)
    m=s['meshes'][0];s['meshes']=[]
    for i in range(4):
        s['meshes'].append(dict(vertices=m['vertices'],triangles=[m['triangles'][i]],materials=[0],normals=[m['normals'][i]],uvs=None))
    split=evaluate(s,tmp_path,sample_count=256)
    assert split['geometry_diagnostic']==base['geometry_diagnostic']
    assert split['alignment']==base['alignment']


def test_missing_and_extra_geometry_are_penalized(tmp_path):
    s=fixture(tmp_path);base=evaluate(s,tmp_path,sample_count=256)
    missing=copy.deepcopy(s);missing['meshes'][0]['vertices'][3][2]=.15
    extra=copy.deepcopy(s);duplicate=copy.deepcopy(extra['meshes'][0]);duplicate['vertices']=(np.asarray(duplicate['vertices'])+[3,0,0]).tolist();extra['meshes'].append(duplicate)
    for changed in (missing,extra):
        result=evaluate(changed,tmp_path,sample_count=256)
        assert result['geometry_diagnostic']<base['geometry_diagnostic']-.1


def test_symmetry_has_no_arbitrary_pose_requirement(tmp_path):
    s=fixture(tmp_path,symmetric=True)
    rotation=np.array([[0,1,0],[0,0,1],[1,0,0]],float)
    s['meshes'][0]['vertices']=(np.asarray(s['meshes'][0]['vertices'])@rotation.T).tolist()
    s['meshes'][0]['normals']=(np.asarray(s['meshes'][0]['normals'])@rotation.T).tolist()
    result=evaluate(s,tmp_path,sample_count=256)
    # Tetrahedron's symmetry can admit multiple equally good alignment rotations.
    assert result['geometry_diagnostic']>.98
    assert np.linalg.det(result['alignment']['rotation'])==pytest.approx(1,abs=1e-5)
    assert result['primary_score'] is None


def test_sampling_stability_exact_and_deformed(tmp_path):
    s=fixture(tmp_path);bad=copy.deepcopy(s);bad['meshes'][0]['vertices'][3][2]*=.5
    good=[];wrong=[]
    for count in (256,1024,4096):
        good.append(evaluate(s,tmp_path,sample_count=count)['geometry_diagnostic'])
        wrong.append(evaluate(bad,tmp_path,sample_count=count)['geometry_diagnostic'])
    assert min(good)>.98
    assert max(good)-min(good)<.01
    assert max(wrong)-min(wrong)<.12
    assert all(a>b+.1 for a,b in zip(good,wrong))


def test_declared_package_boundary_rejects_before_json_decode(monkeypatch):
    import caesrbench.domains.mesh_scene as validator
    monkeypatch.setattr(validator,'MAX_BYTES',64)
    with pytest.raises(ValueError,match='Capture byte limit'):parse_capture(b' '*65,[])
    with pytest.raises(ValueError,match='Capture byte limit'):parse_capture(b'',[])
    # Approved policy is byte bounded, with no separately invented mesh-count cap.
    from caesrbench.domains.scene_limits import PACKAGE_BYTES,VERTICES,TRIANGLES
    assert PACKAGE_BYTES==512*1024*1024 and VERTICES is None and TRIANGLES is None
