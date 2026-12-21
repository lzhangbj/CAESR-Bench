"""Analytic and adversarial tests for invariant rigid metric frames."""
from copy import deepcopy
import unittest

import numpy as np
from scipy.spatial.transform import Rotation

from caesrbench.tasks.d2_1_single_object_motion.data import asset, binding
from caesrbench.tasks.d2_1_single_object_motion.fixture_geometry import box, mesh_scene
from caesrbench.tasks.d2_reconstruction.evaluation import geometry_metrics
from caesrbench.tasks.d2_reconstruction.rigid_frames import (
    anchor_geometry, anchor_quaternion, centroid_position, matrix_quaternion,
    quaternion_inverse, quaternion_matrix, quaternion_multiply, relative_quaternion,
    rigid_frame, rigid_state, surface_centroid,
)


def quat(degrees, axis='z'):
    xyzw = Rotation.from_euler(axis, degrees, degrees=True).as_quat()
    return xyzw[[3, 0, 1, 2]].tolist()


def curve(scene, quaternions=None):
    record = asset(scene)
    result = binding('t0','a0',record,[0.,.5,1.],[[0.,.1,0.],[.2,.3,.1],[.7,-.1,.3]])
    result['quaternions'] = quaternions or [quat(20), quat(90), quat(150)]
    return result


def reparameterize(scene, original, rotation, offset=(0.,0.,0.)):
    """Apply a local rigid frame change and compensate roots at the knots."""
    offset = np.asarray(offset)
    transformed = deepcopy(scene)
    for mesh in transformed['meshes']:
        mesh['vertices'] = (np.asarray(mesh['vertices'])@rotation.T+offset).tolist()
        mesh['normals'] = (np.asarray(mesh['normals'])@rotation.T).tolist()
    changed = deepcopy(original)
    matrices = [quaternion_matrix(q)@rotation.T for q in original['quaternions']]
    changed['quaternions'] = [matrix_quaternion(matrix) for matrix in matrices]
    changed['translations'] = [(np.asarray(p)-matrix@offset).tolist() for p,matrix in zip(original['translations'],matrices)]
    return transformed, changed


class RigidFrameTests(unittest.TestCase):
    def test_centroid_is_exact_triangle_area_integral(self):
        scene = mesh_scene([[0.,0.,0.],[1.,0.,0.],[0.,1.,0.],
                            [10.,0.,0.],[12.,0.,0.],[10.,2.,0.]],
                           [[0,1,2],[3,4,5]],[.5]*3)
        np.testing.assert_allclose(surface_centroid(scene),[8.6,.6,0.],atol=1e-14)
        self.assertFalse(np.allclose(surface_centroid(scene),np.mean(scene['meshes'][0]['vertices'],axis=0)))

    def test_centroid_does_not_depend_on_surface_triangulation(self):
        scene = box([1.,2.,3.],[.5]*3,asymmetric=True)
        mesh = scene['meshes'][0]
        vertices = deepcopy(mesh['vertices'])
        faces = []
        for i,(a,b,c) in enumerate(mesh['triangles']):
            if i % 2:
                faces.append([a,b,c])
            else:
                center = len(vertices)
                vertices.append(np.mean(np.asarray(vertices)[[a,b,c]],axis=0).tolist())
                faces.extend([[a,b,center],[b,c,center],[c,a,center]])
        refined = mesh_scene(vertices,faces,[.5]*3)
        np.testing.assert_allclose(surface_centroid(scene),surface_centroid(refined),atol=1e-14)
        a = anchor_geometry(scene,quat(70))
        b = anchor_geometry(refined,quat(70))
        self.assertLess(geometry_metrics(a,b)['symmetric_surface_m'],1e-12)

    def test_local_rotation_gauge_preserves_geometry_motion_and_normals(self):
        scene = box([.7,.3,.4],[.5]*3,asymmetric=True)
        original = curve(scene)
        local_rotation = Rotation.from_euler('xyz',[37.,-51.,23.],degrees=True).as_matrix()
        changed_scene, changed = reparameterize(scene,original,local_rotation)
        a = rigid_frame(asset(scene),original,.5)
        b = rigid_frame(asset(changed_scene),changed,.5)
        for am,bm in zip(a['scene']['meshes'],b['scene']['meshes']):
            np.testing.assert_allclose(am['vertices'],bm['vertices'],atol=1e-14)
            np.testing.assert_allclose(am['normals'],bm['normals'],atol=1e-14)
        for time in [0.,.17,.5,.843,1.]:
            pa = rigid_state(original,a['centroid_local'],time,.5)
            pb = rigid_state(changed,b['centroid_local'],time,.5)
            np.testing.assert_allclose(pa['translation'],pb['translation'],atol=1e-13)
            np.testing.assert_allclose(quaternion_matrix(pa['quaternion']),quaternion_matrix(pb['quaternion']),atol=1e-13)

    def test_origin_shift_with_constant_orientation_preserves_full_curve(self):
        scene = box([.7,.3,.4],[.5]*3,asymmetric=True)
        original = curve(scene,[quat(35)]*3)
        changed_scene, changed = reparameterize(scene,original,np.eye(3),[.2,-.1,.4])
        a,b = surface_centroid(scene),surface_centroid(changed_scene)
        for time in np.linspace(0.,1.,17):
            np.testing.assert_allclose(centroid_position(original,a,time),centroid_position(changed,b,time),atol=1e-14)
        ga = anchor_geometry(scene,anchor_quaternion(original,.5))
        gb = anchor_geometry(changed_scene,anchor_quaternion(changed,.5))
        self.assertLess(geometry_metrics(ga,gb)['symmetric_surface_m'],1e-13)

    def test_rotating_origin_compensation_at_knots_is_not_midpoint_equivalence(self):
        scene = box([.7,.3,.4],[.5]*3)
        original = curve(scene)
        changed_scene, changed = reparameterize(scene,original,np.eye(3),[.3,0.,0.])
        a,b = surface_centroid(scene),surface_centroid(changed_scene)
        for time in original['times']:
            np.testing.assert_allclose(centroid_position(original,a,time),centroid_position(changed,b,time),atol=1e-14)
        difference = np.linalg.norm(np.asarray(centroid_position(original,a,.25))-centroid_position(changed,b,.25))
        self.assertGreater(difference,.03)

    def test_anchor_geometry_is_centred_and_does_not_mutate_scene(self):
        scene = box([1.,2.,3.],[.5]*3,asymmetric=True)
        for vertex in scene['meshes'][0]['vertices']:
            vertex[0] += 4.
        snapshot = deepcopy(scene)
        transformed = anchor_geometry(scene,quat(90,'x'))
        self.assertEqual(scene,snapshot)
        np.testing.assert_allclose(surface_centroid(transformed),np.zeros(3),atol=1e-14)
        normal = np.asarray(snapshot['meshes'][0]['normals'][0][0])
        np.testing.assert_allclose(transformed['meshes'][0]['normals'][0][0],quaternion_matrix(quat(90,'x'))@normal,atol=1e-14)
        self.assertEqual(transformed['materials'],scene['materials'])

    def test_anchor_orientation_error_is_preserved_in_geometry(self):
        scene = box([1.,2.,3.],[.5]*3,asymmetric=True)
        a,b = anchor_geometry(scene,quat(0)),anchor_geometry(scene,quat(90))
        self.assertGreater(geometry_metrics(a,b)['symmetric_surface_m'],.05)

    def test_relative_rotation_is_world_order_and_quaternion_sign_invariant(self):
        scene = box([1.,2.,3.],[.5]*3)
        original = curve(scene,[quat(35,'x'),quat(55,'y'),quat(75,'z')])
        actual = quaternion_matrix(relative_quaternion(original,1.,0.))
        expected = quaternion_matrix(original['quaternions'][-1])@quaternion_matrix(original['quaternions'][0]).T
        np.testing.assert_allclose(actual,expected,atol=1e-14)
        original['quaternions'] = [[-v for v in q] for q in original['quaternions']]
        np.testing.assert_allclose(quaternion_matrix(relative_quaternion(original,1.,0.)),expected,atol=1e-14)

    def test_missing_anchor_clamps_only_anchor_orientation(self):
        scene = box([1.,2.,3.],[.5]*3)
        original = curve(scene)
        original['times'] = [.2,.5,.8]
        original['active_intervals'] = [[.3,.7]]
        np.testing.assert_allclose(quaternion_matrix(anchor_quaternion(original,0.)),quaternion_matrix(original['quaternions'][0]),atol=1e-14)
        np.testing.assert_allclose(quaternion_matrix(anchor_quaternion(original,1.)),quaternion_matrix(original['quaternions'][-1]),atol=1e-14)
        # Frame utility returns geometry despite missing presence; caller scores it separately.
        self.assertIn('scene',rigid_frame(asset(scene),original,0.))
        with self.assertRaises(ValueError):
            centroid_position(original,surface_centroid(scene),0.)
        with self.assertRaises(ValueError):
            relative_quaternion(original,1.,0.)

    def test_quaternion_helpers_handle_half_turns_and_reject_nonrotations(self):
        for axis in ('x','y','z'):
            q = quat(180,axis)
            np.testing.assert_allclose(quaternion_matrix(matrix_quaternion(quaternion_matrix(q))),quaternion_matrix(q),atol=1e-14)
            np.testing.assert_allclose(quaternion_matrix(quaternion_multiply(q,quaternion_inverse(q))),np.eye(3),atol=1e-14)
        with self.assertRaises(ValueError):
            matrix_quaternion(np.diag([1.,1.,-1.]))
        with self.assertRaises(ValueError):
            matrix_quaternion(np.diag([2.,1.,1.]))
        with self.assertRaises(ValueError):
            quaternion_matrix([2.,0.,0.,0.])

    def test_degenerate_surface_and_articulated_asset_are_rejected(self):
        scene = box([1.,2.,3.],[.5]*3)
        invalid = deepcopy(scene)
        invalid['meshes'][0]['triangles'][0] = [0,0,0]
        with self.assertRaises(ValueError):
            surface_centroid(invalid)
        original = curve(scene)
        record = asset(scene)
        record['rig'] = {'joints':[]}
        with self.assertRaises(ValueError):
            rigid_frame(record,original,.5)


if __name__ == '__main__':
    unittest.main()
