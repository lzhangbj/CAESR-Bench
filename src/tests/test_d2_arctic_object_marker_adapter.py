import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from caesrbench.tasks.d2_reconstruction import arctic_object_marker_adapter as m


def tetra():
    return np.array([[0.,0.,0.],[1.,0.,0.],[0.,1.,0.],[0.,0.,1.]]), np.array([[0,2,1],[0,1,3],[1,2,3],[2,0,3]])


def test_volume_centroid_known_tetrahedron():
    v,f=tetra()
    np.testing.assert_allclose(m.hull_volume_centroid(v,f),[.25,.25,.25],atol=1e-14)


def test_hull_ignores_duplicate_faces_interior_points_and_unused_vertices():
    v,f=tetra();expected=m.hull_volume_centroid(v,f)
    # Interior triangles and repeated geometry do not alter the convex envelope.
    vv=np.r_[v,[[.1,.1,.1],[.2,.1,.1],[.1,.2,.1],[100.,100.,100.]]]
    ff=np.r_[f,f,f[:1],[[4,5,6]]]
    np.testing.assert_allclose(m.hull_volume_centroid(vv,ff),expected,atol=1e-14)


def test_coplanar_subdivision_preserves_frame_centroid():
    v,f=tetra();vv=np.r_[v,[v[f[0]].mean(0)]]
    a,b,c=f[0];ff=np.r_[f[1:],[[a,b,4],[b,c,4],[c,a,4]]]
    np.testing.assert_allclose(m.hull_volume_centroid(v,f),m.hull_volume_centroid(vv,ff),atol=1e-14)


def test_hull_centroid_is_rigidly_equivariant():
    v,f=tetra();r=Rotation.from_rotvec([.2,.4,-.6]).as_matrix();p=np.array([4.,-2.,1.])
    np.testing.assert_allclose(m.hull_volume_centroid(v@r.T+p,f),r@m.hull_volume_centroid(v,f)+p,atol=1e-13)


def test_hinge_axis_origin_slide_does_not_change_frame():
    c=[.1,.2,.3];axis=[0.,0.,-1.]
    np.testing.assert_allclose(m.axis_centroid_frame(c,[0.,0.,0.],axis),m.axis_centroid_frame(c,[0.,0.,12.],axis),atol=1e-14)


def test_frame_is_equivariant_under_world_rigid_transform():
    c=np.array([.1,.2,.3]);p=np.zeros(3);axis=np.array([0.,0.,-1.]);f=m.axis_centroid_frame(c,p,axis)
    r=Rotation.from_rotvec([.5,-.2,.3]).as_matrix();t=np.array([1.,2.,3.])
    moved=m.axis_centroid_frame(r@c+t,r@p+t,r@axis)
    np.testing.assert_allclose(moved[:3,:3],r@f[:3,:3],atol=1e-14)
    np.testing.assert_allclose(moved[:3,3],r@f[:3,3]+t,atol=1e-14)


@pytest.mark.parametrize('centroid,axis',[([0.,0.,.2],[0.,0.,1.]),([1.,0.,0.],[0.,0.,0.])])
def test_undefined_frame_fails_closed(centroid,axis):
    with pytest.raises(ValueError):m.axis_centroid_frame(centroid,[0.,0.,0.],axis)


def test_flat_part_hull_fails_closed():
    with pytest.raises(ValueError):m.hull_volume_centroid([[0.,0.,0.],[1.,0.,0.],[0.,1.,0.],[1.,1.,0.]],[[0,1,2],[1,3,2]])


def test_nominal_layout_calibration_does_not_claim_surface_attachment():
    geometry=dict(version=m.VERSION,centroids={'base':np.array([.1,0.,0.]),'hinge':np.array([.1,0.,.04])},hinge_rest=np.eye(4),axis=np.array([0.,0.,-1.]))
    calibration=m.calibrate_released_layout(geometry,{'A':{'part':'base','position_m':[.2,.03,.01]}})
    binding=dict(times=[0.,1.],translations=[[1.,2.,3.]]*2,quaternions=[[1.,0.,0.,0.]]*2,joints={'hinge':[0.,0.]})
    result=m.predict_object_marker_centers(geometry,binding,.5,calibration)
    np.testing.assert_allclose(result['A'],[1.2,2.03,3.01],atol=1e-14)
    assert calibration['physical_surface_attachment_claim'] is False
    binding['active_intervals']=[[0.,.25]]
    assert m.predict_object_marker_centers(geometry,binding,.5,calibration)=={}
