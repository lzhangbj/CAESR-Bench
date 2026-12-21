"""Engineering fixtures only; these are not horse-source qualification."""
import copy
import math
import unittest
import numpy as np
from caesrbench.tasks.d3_construction.horse_contract import VERSION,make_motion_spec,queries,policy,policy_digest
from caesrbench.tasks.d3_construction.horse_metrics import measure,landmarks,deformation,aggregate
from caesrbench.tasks.d3_construction.contract import contract,validate_contract


def fixture():
    v=np.array([[0.,0.,0.],[1.,0.,0.],[0.,1.,0.],[0.,0.,1.]])
    f=np.array([[0,2,1],[0,1,3],[1,2,3],[2,0,3]])
    marks={f'p{i}':dict(component='body',indices=[i],weights=[1.]) for i in range(4)}
    def vertices(t):
        a=.2*math.sin(2*math.pi*t);c,s=math.cos(a),math.sin(a)
        return v@np.array([[c,-s,0],[s,c,0],[0,0,1]]).T
    targets=[dict(time=t,positions={k:vertices(t)[i].tolist() for i,k in enumerate(marks)}) for t in [0.,.125,.25,.375,.5,.625,.75,.875,1.]]
    m=dict(version=VERSION,character_length_m=1.,ground_z=0.,cycle_displacement=[0.,0.,0.],
           meshes=dict(body=dict(vertex_count=4,identity_sha256='a'*64)),landmarks=marks,targets=targets,
           contacts=[dict(landmark='p0',interval=[0.,1.],ground_velocity=[0.,0.,0.])],sample_count=48)
    spec=make_motion_spec(m)
    states={q['id']:dict(body=dict(vertices=v.copy() if q['id']=='rest' else vertices(q['time']),triangles=f.copy())) for q in queries(spec)}
    abl={q['id']:dict(body=.1) for q in queries(spec)[1:]}
    return spec,states,abl


class HorseTests(unittest.TestCase):


    def test_missing_rig_and_collision_evidence_never_pass(self):
        spec,states,_=fixture();q,g=measure(states,spec)
        self.assertIsNone(q['rig']);self.assertIsNone(g['rig_dependency']);self.assertIsNone(g['sampled_self_intersections'])

    def test_alternate_smooth_interpolation_is_not_source_matching(self):
        spec,states,abl=fixture()
        q,g=measure(states,spec,ablation=abl,crossing_gate=True)
        self.assertGreater(q['keypoints'],.999);self.assertGreater(q['deformation'],.99)
        self.assertTrue(all(g.values()))
        # Alter only unsupplied timestamps, coherently and by a small amount.
        target_times={r['time'] for r in spec['organic_keypoints']['targets']}
        for item in queries(spec)[1:]:
            if item['time'] not in target_times:states[item['id']]['body']['vertices'][:,0]+=.0001
        alt,_=measure(states,spec,ablation=abl,crossing_gate=True)
        self.assertEqual(q['keypoints'],alt['keypoints'])
        self.assertGreater(alt['temporal'],.8)

    def test_frozen_shifted_and_broken_loop_detected(self):
        spec,states,abl=fixture();good,_=measure(states,spec,ablation=abl,crossing_gate=True)
        frozen=copy.deepcopy(states)
        for state in frozen.values():state['body']['vertices']=states['rest']['body']['vertices'].copy()
        q,_=measure(frozen,spec,ablation=abl,crossing_gate=True)
        self.assertLess(q['keypoints'],good['keypoints']-.1)
        broken=copy.deepcopy(states);broken[queries(spec)[-1]['id']]['body']['vertices']+=.1
        q,_=measure(broken,spec,ablation=abl,crossing_gate=True)
        self.assertLess(q['temporal'],good['temporal'])

    def test_collapse_penetration_and_disconnected_rig(self):
        spec,states,abl=fixture();good,_=measure(states,spec,ablation=abl,crossing_gate=True)
        bad=copy.deepcopy(states)
        for name,state in bad.items():
            if name!='rest':state['body']['vertices']*=.05;state['body']['vertices'][:,2]-=.2
        q,_=measure(bad,spec,ablation=abl,crossing_gate=True)
        self.assertLess(q['deformation'],good['deformation']);self.assertLess(q['contact'],good['contact'])
        zero={k:dict(body=0.) for k in abl};q,g=measure(states,spec,ablation=zero,crossing_gate=True)
        self.assertEqual(q['rig'],0);self.assertFalse(g['rig_dependency'])

    def test_retopology_rejected(self):
        _,states,_=fixture();rest=states['rest']['body'];bad=copy.deepcopy(rest);bad['triangles']=bad['triangles'][::-1]
        with self.assertRaises(ValueError):deformation(bad,rest)

    def test_local_collapse_cannot_hide_in_healthy_components(self):
        spec,states,abl=fixture()
        for name in ['hair','eyes']:
            spec['components'].append(name)
            spec['organic_keypoints']['meshes'][name]=copy.deepcopy(spec['organic_keypoints']['meshes']['body'])
            for state in states.values():state[name]=copy.deepcopy(state['body'])
            for row in abl.values():row[name]=.1
        for q in queries(spec)[1:]:states[q['id']]['body']['vertices']*=.1
        detail={};quality,gates=measure(states,spec,ablation=abl,crossing_gate=True,diagnostics=detail)
        self.assertGreater(quality['deformation'],.5)
        self.assertFalse(gates['local_deformation'])
        self.assertFalse(aggregate(quality,gates)['candidate_success'])
        self.assertEqual(detail['components']['body']['max_collapsed_area'],1.)

    def test_diagnostics_do_not_change_scores_or_missing_evidence(self):
        spec,states,abl=fixture();detail={}
        expected=measure(states,spec,ablation=abl)
        actual=measure(states,spec,ablation=abl,diagnostics=detail)
        self.assertEqual(actual,expected)
        self.assertIsNone(aggregate(*actual)['candidate_score'])
        self.assertAlmostEqual(detail['keypoint_error_m']['maximum'],0)



if __name__=='__main__':unittest.main()
