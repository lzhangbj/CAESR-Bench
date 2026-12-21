"""Regression for numerical registration when surface queries use float32."""
import json
import numpy as np
from scipy.spatial.transform import Rotation
from caesrbench.tasks.d1_common.geometry import Surface, sample
from caesrbench.tasks.d1_common.evaluation import evaluate


def test_exact_similarity_survives_float32_surface_queries(tmp_path, monkeypatch):
    from test_d1_static_common import capture
    original=Surface.query
    def float_query(self,points):
        return original(self,np.asarray(points,dtype=np.float32)).astype(np.float32)
    monkeypatch.setattr(Surface,'query',float_query)
    scene=capture();vertices=np.asarray(scene['meshes'][0]['vertices']);faces=np.asarray(scene['meshes'][0]['triangles'])
    (tmp_path/'public').mkdir();(tmp_path/'private').mkdir()
    points=sample(vertices,faces,3000)
    np.savez(tmp_path/'private/reference.npz',points=points,vertices=vertices,triangles=faces)
    (tmp_path/'private/reference.json').write_text(json.dumps(dict(task_id='D1.2',reference_kind='mesh',distance_bands=[.005,.01,.02],normalization_scale=3.,cameras=dict(inputs=scene['cameras'],hidden=[]))))
    (tmp_path/'public/observations.json').write_text(json.dumps([dict(id=c['id']) for c in scene['cameras']]))
    (tmp_path/'public/task_profile.json').write_text(json.dumps(dict(task_id='D1.2',shared_intrinsics=False,image_sizes={c['id']:[320,180] for c in scene['cameras']})))
    rotation=Rotation.from_rotvec([.19,-.24,.31]).as_matrix()
    scene['meshes'][0]['vertices']=(3.7*(vertices@rotation.T)+[4,-3,2]).tolist()
    scene['meshes'][0]['normals']=(np.asarray(scene['meshes'][0]['normals'])@rotation.T).tolist()
    # Deliberately leave camera estimates wrong: only geometry may set the fit.
    result=evaluate(scene,tmp_path,sample_count=512)
    assert result['geometry_diagnostic']>.999
    refinement=result['alignment']['exact_refinement']
    assert refinement['accepted'] and refinement['converged']
    assert refinement['final_cost']<refinement['initial_cost']
    assert refinement['nfev']<=32 and refinement['query_calls']<=32*15+2
    np.testing.assert_allclose(refinement['step_sizes'],[1e-4]*3+[3e-4]*3+[1e-4])
