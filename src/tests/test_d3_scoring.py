"""Candidate policy tests: non-compensation, missing data, domains and real defects."""
import copy
import math
import unittest
from unittest.mock import patch
import numpy as np
from caesrbench.tasks.d3_construction.scoring import credit,aggregate,score_diagnostics
from caesrbench.tasks.d3_construction.scoring_policy import candidate_policy,control_endpoints
from caesrbench.tasks.d3_construction.scoring_coverage import coverage
from caesrbench.tasks.d3_construction.query_domain import validate_scoring_queries
from caesrbench.tasks.d3_construction.evaluation import geometry_metrics
from caesrbench.tasks.d3_construction.structural_metrics import local_structure
from caesrbench.tasks.d3_construction.contract import contract


class CandidateScoringTests(unittest.TestCase):
    def test_weights_complete_and_mutation_cannot_change_global_policy(self):
        for task in ['D3.3']:
            p=candidate_policy(task);self.assertAlmostEqual(sum(p['weights'].values()),1)
            p['weights']['geometry']=99;self.assertLess(candidate_policy(task)['weights']['geometry'],1)

    def test_missing_component_never_renormalized_and_hard_gates_cannot_be_bought(self):
        for task in ['D3.3']:
            components={k:1. for k in candidate_policy(task)['weights']}
            good=aggregate(task,components,gates={'integrity':True},coverage_complete=True)
            self.assertEqual(good['candidate_score'],100);self.assertTrue(good['candidate_success'])
            failed=aggregate(task,components,gates={'integrity':False},coverage_complete=True)
            self.assertEqual(failed['candidate_score'],100);self.assertFalse(failed['candidate_success'])
            unknown=aggregate(task,components,gates={'contact':None},coverage_complete=True)
            self.assertIsNone(unknown['candidate_score'])
            components['appearance']=None
            missing=aggregate(task,components,gates={},coverage_complete=True)
            self.assertIsNone(missing['candidate_score']);self.assertEqual(missing['missing_components'],['appearance'])

    def test_minimum_component_and_bad_numeric_measurements(self):
        p=candidate_policy('D3.3');q={k:1. for k in p['weights']};q['structural_quality']=.49
        r=aggregate('D3.3',q,gates={'integrity':True},coverage_complete=True)
        self.assertGreater(r['candidate_score'],70);self.assertFalse(r['candidate_success'])
        for bad in [float('nan'),float('inf'),-1]:
            with self.assertRaises(ValueError):credit(bad,.01,.1)
        with self.assertRaises(ValueError):aggregate('D3.3',q,gates={'integrity':1},coverage_complete=True)

    def test_real_retriangulation_passes_but_shift_lowers_geometry_and_shape(self):
        vertices=np.array([[0.,0,0],[1,0,0],[1,1,0],[0,1,0]])
        ref={'vertices':vertices,'triangles':np.array([[0,1,2],[0,2,3]])}
        alt={'vertices':vertices,'triangles':np.array([[0,1,3],[1,2,3]])}
        bad={'vertices':vertices+[0,0,.05],'triangles':ref['triangles']}
        self.assertAlmostEqual(geometry_metrics(alt,ref,tolerance=.002,scale=.01,samples=64)['soft_fscore'],1)
        self.assertLess(geometry_metrics(bad,ref,tolerance=.002,scale=.01,samples=64)['soft_fscore'],.01)
        self.assertLess(local_structure(alt,ref)['errors']['profile_area_l1_fraction'],1e-10)
        self.assertGreater(local_structure(bad,ref)['errors']['profile_area_l1_fraction'],.1)



    def test_repeating_one_robot_pose_cannot_satisfy_combined_coverage(self):
        spec=contract('D3.3');spec['controls']={k:dict(min=-1.,max=1.,default=0.,unit='radians') for k in ['a','b']}
        qs=[dict(id='baseline',time=0.,controls={'a':0.,'b':0.})]
        for name in ['a','b']:
            for value in [-1.,1.]:qs.append(dict(id=f'{name}{value}',time=0.,controls={**qs[0]['controls'],name:value}))
        qs.extend(dict(id=f'combined{i}',time=0.,controls={'a':.5,'b':.5}) for i in range(8))
        r=coverage({'queries':[{'query':q,'renders':[{}, {}, {}]} for q in qs]},spec)
        self.assertEqual(r['combined_robot_queries'],1);self.assertFalse(r['complete'])

    def test_animal_midclip_or_compound_override_is_reference_error(self):
        for q in [dict(time=.5,controls={'head_pitch':.1}),dict(time=0.,controls={'head_pitch':.1,'body_arch':.1})]:
            with self.assertRaises(ValueError):validate_scoring_queries([q],{'task_id':'D3.5'})


if __name__=='__main__':unittest.main()
