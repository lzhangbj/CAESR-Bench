"""Independent regressions for endpoint, dependency and temporal score coverage."""
import unittest
from unittest.mock import patch
from caesrbench.tasks.d3_construction.scoring import _responsive, score_diagnostics
from caesrbench.tasks.d3_construction.scoring_coverage import coverage


class ScoringReviewTests(unittest.TestCase):
    def test_one_bad_required_region_cannot_hide_in_high_average(self):
        from caesrbench.tasks.d3_construction.scoring import _required_region_geometry
        from caesrbench.tasks.d3_construction.scoring_policy import candidate_policy
        regions=['part_'+str(i) for i in range(10)]
        contract={'task_id':'D3.3','components':regions}
        queries=[{'id':'baseline'},{'id':'pose'}]
        rows=[dict(query=q['id'],region=r,soft_fscore=.42 if r==regions[0] and q['id']=='pose' else 1.)
              for q in queries for r in regions]
        policy=candidate_policy('D3.3')
        self.assertGreater(sum(r['soft_fscore'] for r in rows)/len(rows),.97)
        self.assertFalse(_required_region_geometry(rows,queries,contract,policy))
        rows[10]['soft_fscore']=.5
        self.assertTrue(_required_region_geometry(rows,queries,contract,policy))
        self.assertIsNone(_required_region_geometry(rows[:-1],queries,contract,policy))
        self.assertIsNone(_required_region_geometry(rows+[rows[0]],queries,contract,policy))


    def test_default_at_endpoint_counts_as_isolated_robot_pair_endpoint(self):
        controls = {
            'knee': {'min': 0., 'max': 1., 'default': 0.},
            'hip': {'min': -1., 'max': 1., 'default': 0.},
        }
        queries = [dict(id='baseline', time=0., controls={'knee': 0., 'hip': 0.}),
                   dict(id='knee_max', time=0., controls={'knee': 1., 'hip': 0.}),
                   dict(id='hip_min', time=0., controls={'knee': 0., 'hip': -1.}),
                   dict(id='hip_max', time=0., controls={'knee': 0., 'hip': 1.})]
        queries += [dict(id=f'combined_{i}', time=0., controls={'knee': (i+1)/10, 'hip': .5}) for i in range(8)]
        record = {'queries': [{'query': q, 'renders': [{}, {}, {}]} for q in queries]}
        measured = coverage(record, {'task_id': 'D3.3', 'controls': controls})
        self.assertEqual(measured['missing_control_endpoints'], [])
        self.assertTrue(measured['complete'])

    def test_negligible_secondary_response_cannot_hide_frozen_primary_witness(self):
        regions = [dict(reference_centroid_response_m=.1, actual_centroid_response_m=0.,
                        reference_covariance_response_m2=0., actual_covariance_response_m2=0.),
                   dict(reference_centroid_response_m=.00001, actual_centroid_response_m=.00001,
                        reference_covariance_response_m2=0., actual_covariance_response_m2=0.)]
        self.assertFalse(_responsive(regions))
        regions[0]['actual_centroid_response_m'] = .1
        self.assertTrue(_responsive(regions))




if __name__ == '__main__':
    unittest.main()
