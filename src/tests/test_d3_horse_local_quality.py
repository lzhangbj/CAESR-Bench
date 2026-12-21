"""Opt-in local deformation gate and legacy policy compatibility."""
import copy
import json
import unittest
import numpy as np
from test_d3_horse_keypoints import fixture
from caesrbench.tasks.d3_construction.horse_contract import policy, policy_digest, queries, LOCAL_POLICY_VERSION
from caesrbench.tasks.d3_construction.horse_metrics import local_extension, measure, aggregate
from caesrbench.tasks.d3_construction.contract import validate_contract


class HorseLocalQualityTests(unittest.TestCase):

    def test_unknown_revision_rejected(self):
        spec,_,_=fixture();spec['organic_keypoints']['scoring_revision']='future'
        with self.assertRaises(ValueError):validate_contract(spec)
        with self.assertRaises(ValueError):policy(spec)

    def test_rigid_transform_and_uniform_units_preserved(self):
        _,states,_=fixture();r=states['rest']['body'];m=copy.deepcopy(r)
        m['vertices']=m['vertices'][:,[1,2,0]]+[8,-3,5]
        self.assertEqual(local_extension(m,r,1)['maximum_normalized'],0.)
        m['vertices'][3]+=np.array([0,0,8])
        first=local_extension(m,r,1)['maximum_normalized']
        m['vertices']*=100;r=copy.deepcopy(r);r['vertices']*=100
        self.assertAlmostEqual(first,local_extension(m,r,100)['maximum_normalized'])

    def test_tiny_edges_do_not_create_ratio_false_positive(self):
        r=dict(vertices=np.array([[0.,0.,0.],[1e-8,0.,0.],[0.,.01,0.]]),triangles=np.array([[0,1,2]]))
        m=copy.deepcopy(r);m['vertices'][1,0]=.001
        self.assertLess(local_extension(m,r,1)['maximum_normalized'],.04)
        m['vertices'][1,0]=.1
        self.assertGreater(local_extension(m,r,1)['maximum_normalized'],.04)

    def test_one_bad_sample_cannot_be_averaged_away(self):
        spec,states,ablation=fixture();spec['organic_keypoints']['scoring_revision']=LOCAL_POLICY_VERSION
        q=queries(spec)[7];states[q['id']]['body']['vertices'][3,2]+=4
        detail={};quality,gates=measure(states,spec,ablation=ablation,crossing_gate=True,diagnostics=detail)
        self.assertGreater(quality['deformation'],.9)
        self.assertFalse(gates['localized_extension'])
        self.assertFalse(aggregate(quality,gates,spec)['candidate_success'])
        self.assertEqual(detail['components']['body']['localized_extension']['query'],q['id'])

    def test_all_components_checked_even_without_landmarks(self):
        spec,states,ablation=fixture();spec['organic_keypoints']['scoring_revision']=LOCAL_POLICY_VERSION
        spec['components'].append('hair');spec['organic_keypoints']['meshes']['hair']=copy.deepcopy(spec['organic_keypoints']['meshes']['body'])
        for s in states.values():s['hair']=copy.deepcopy(s['body'])
        for a in ablation.values():a['hair']=.1
        states[queries(spec)[5]['id']]['hair']['vertices'][3,2]+=4
        _,g=measure(states,spec,ablation=ablation,crossing_gate=True)
        self.assertFalse(g['localized_extension'])

    def test_missing_witness_stays_incomplete(self):
        spec,states,_=fixture();spec['organic_keypoints']['scoring_revision']=LOCAL_POLICY_VERSION
        q,g=measure(states,spec)
        self.assertIsNone(aggregate(q,g,spec)['candidate_score'])

    def test_invalid_geometry_rejected(self):
        _,states,_=fixture();r=states['rest']['body'];m=copy.deepcopy(r);m['vertices'][0,0]=float('nan')
        with self.assertRaises(ValueError):local_extension(m,r,1)
        m=copy.deepcopy(r);m['triangles']=m['triangles'][::-1]
        with self.assertRaises(ValueError):local_extension(m,r,1)
        with self.assertRaises(ValueError):local_extension(r,r,0)



if __name__=='__main__':unittest.main()
