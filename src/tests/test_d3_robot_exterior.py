"""Observable robot policy: ambiguity controls and finite-projection behavior."""
import unittest
import hashlib
import json
import numpy as np
from caesrbench.domains.d3_geometry import box
from caesrbench.tasks.d3_construction import robot_exterior as exterior


def cube(size=(1,1,1),center=(0,0,0)):
    m=box(size,center);return dict(vertices=np.asarray(m['vertices'],float),triangles=np.asarray(m['triangles'],np.int32))


def combine(meshes):
    vertices=[];faces=[];offset=0
    for m in meshes:
        vertices.extend(m['vertices']);faces.extend(m['triangles']+offset);offset+=len(m['vertices'])
    return dict(vertices=np.asarray(vertices),triangles=np.asarray(faces))


class ExteriorTests(unittest.TestCase):
    def setUp(self):
        self.reference=cube();self.frame=exterior.frame(self.reference)
        self.profiles=exterior.profiles(self.reference,self.frame)

    def compare(self,mesh):
        p=exterior.profiles(mesh,self.frame)
        return exterior.compare_profiles(p,self.profiles,mesh,self.frame)

    def test_hidden_interiors_leave_all_measurements_unchanged(self):
        inner=[cube((.2,)*3,(x,y,z)) for x in (-.125,.125) for y in (-.125,.125) for z in (-.125,.125)]
        changed=combine([self.reference,*inner]);p=exterior.profiles(changed,self.frame)
        result=self.compare(changed)
        self.assertAlmostEqual(result['geometry_quality'],1)
        self.assertAlmostEqual(result['structural_quality'],1)
        for key in ('area','centroid','covariance'):
            np.testing.assert_allclose(exterior.moments(p,self.frame)[key],exterior.moments(self.profiles,self.frame)[key],atol=1e-14)

    def test_duplicate_faces_winding_and_unused_vertices_are_irrelevant(self):
        changed=dict(vertices=np.vstack([self.reference['vertices'],[1e5]*3]),
            triangles=np.vstack([self.reference['triangles'],self.reference['triangles'][:,::-1]]))
        result=self.compare(changed)
        self.assertAlmostEqual(result['geometry_quality'],1)
        self.assertAlmostEqual(result['structural_quality'],1)

    def test_large_translation_and_outside_grid_extra_surface_fail(self):
        shifted=cube(center=(.05,0,0))
        self.assertLess(self.compare(shifted)['geometry_quality'],.5)
        extra=combine([self.reference,cube((.01,)*3,(2,0,0))])
        self.assertLess(self.compare(extra)['geometry_quality'],.01)

    def test_flat_projection_impostor_fails_depth(self):
        flat=cube((1,1,.001));result=self.compare(flat)
        self.assertLess(result['geometry_quality'],.5)
        self.assertLess(result['structural_quality'],.5)

    def test_changed_tessellation_preserves_hits(self):
        v=self.reference['vertices'].tolist();faces=[]
        for triangle in self.reference['triangles']:
            center=np.asarray(v)[triangle].mean(0);index=len(v);v.append(center.tolist())
            for a,b in ((0,1),(1,2),(2,0)):faces.append([triangle[a],triangle[b],index])
        refined=dict(vertices=np.asarray(v),triangles=np.asarray(faces))
        result=self.compare(refined)
        self.assertAlmostEqual(result['geometry_quality'],1)
        self.assertAlmostEqual(result['structural_quality'],1)

    def test_distant_geometry_cannot_choose_a_favorable_grid(self):
        self.assertLess(self.compare(cube(center=(2,2,2)))['geometry_quality'],.01)

    def test_closed_interior_box_does_not_hide_open_cavity(self):
        # Remove the top face from a real cavity: rays must see its floor.
        outer=self.reference;v=outer['vertices'];f=outer['triangles']
        keep=~np.all(v[f][:,:,2]>.49,axis=1)
        hollow=dict(vertices=v,triangles=f[keep])
        p=exterior.profiles(hollow,self.frame)
        center=exterior.RESOLUTION//2
        self.assertLess(p[2]['high'][center,center],.49)

    def test_policy_opt_in_is_explicit(self):
        self.assertFalse(exterior.is_exterior({'task_id':'D3.3','profile':'d3.3-construction-v2-candidate'}))
        self.assertTrue(exterior.is_exterior({'task_id':'D3.3','profile':exterior.PROFILE}))
        p=exterior.policy();self.assertEqual(p['minimum_total_score'],70)
        self.assertEqual(p['minimum_component_quality'],.5)

    def test_receipt_identity_binds_exterior_policy_not_legacy_policy(self):
        from caesrbench.tasks.d3_construction.scoring_policy import contract_policy_digest,policy_digest
        spec={'task_id':'D3.3','profile':exterior.PROFILE}
        expected=hashlib.sha256(json.dumps(exterior.policy(),sort_keys=True,allow_nan=False).encode()).hexdigest()
        self.assertEqual(contract_policy_digest(spec),expected)
        self.assertNotEqual(expected,policy_digest('D3.3'))
        self.assertNotIn('soft surface F-score',exterior.policy()['metric_definitions']['required_region_geometry_gate'])

    def test_exterior_public_transport_keeps_private_paths_out(self):
        from caesrbench.runtime.public_stream import public_name,PUBLIC_BYTES
        self.assertEqual(PUBLIC_BYTES[exterior.PROFILE],2048)
        self.assertEqual(public_name('construction_details_v4.json',exterior.PROFILE),'construction_details_v4.json')
        with self.assertRaises(ValueError):public_name('private/reference.blend',exterior.PROFILE)

    def test_moving_reference_grid_cannot_make_frozen_geometry_respond(self):
        from caesrbench.tasks.d3_construction.scoring import _responsive
        moved=cube(center=(.4,0,0));moving_frame=exterior.frame(moved)
        baseline=exterior.response_moments(self.reference)
        old=exterior.moments(exterior.profiles(self.reference,moving_frame),moving_frame)
        self.assertGreater(np.linalg.norm(old['centroid']-baseline['centroid']),.01)
        actual={'baseline':{'part':baseline},'probe':{'part':exterior.response_moments(self.reference)}}
        reference={'baseline':{'part':baseline},'probe':{'part':exterior.response_moments(moved)}}
        row=exterior.response_rows(actual,reference,[{'id':'baseline'},{'id':'probe'}])['rows'][1]['regions']['part']
        self.assertEqual(row['actual_centroid_response_m'],0.)
        self.assertEqual(row['actual_covariance_response_m2'],0.)
        self.assertFalse(_responsive([row]))

    def test_rotation_response_survives_stationary_centroid(self):
        base=cube();base['vertices']*=np.array([.1,.03,.02])
        center=base['vertices'].mean(0)
        moved={**base,'vertices':(base['vertices']-center)[:,[1,0,2]]+center}
        baseline=exterior.response_moments(base)
        actual={'baseline':{'body':baseline},'turn':{'body':baseline}}
        reference={'baseline':{'body':baseline},'turn':{'body':exterior.response_moments(moved)}}
        row=exterior.response_rows(actual,reference,[{'id':'baseline'},{'id':'turn'}])['rows'][1]['regions']['body']
        self.assertLess(row['reference_centroid_response_m'],1e-12)
        self.assertGreater(row['reference_covariance_response_m2'],1e-5)
        self.assertEqual(row['actual_covariance_response_m2'],0.)


if __name__=='__main__':unittest.main()
