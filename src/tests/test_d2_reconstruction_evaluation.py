"""Adversarial geometry, appearance and motion tests for joint reconstruction."""
from copy import deepcopy
from pathlib import Path
import tempfile
import json
import shutil
import unittest

import numpy as np
from PIL import Image

from caesrbench.tasks.d2_1_single_object_motion.data import asset, binding
from caesrbench.tasks.d2_1_single_object_motion.fixture_geometry import box, camera, mesh_scene
from caesrbench.domains.animated_scene import evaluate_animation
from caesrbench.tasks.d2_reconstruction.evaluation import (
    DEFAULT_SCALES, appearance_metrics, build_interaction_policy, contact_policy_metrics, convex_contact_scan, continuous_temporal_metrics, credit, geometry_metrics, interaction_metrics,
    motion_metrics, pose_states, render, surface_gap, _private_file, evaluate, InvalidCaseError, InvalidSubmissionError,
)


def fixture():
    assets = {'a0': asset(box([.4, .3, .2], [.8, .2, .1]))}
    capture = dict(version='d2-animation-v1', interval=[0., 1.], bindings=[
        binding('t0', 'a0', assets['a0'], [0., .5, 1.], [[-.2, 0., .1], [0., 0., .1], [.2, 0., .1]])])
    contract = dict(targets=[dict(target_id='t0', asset_id='a0', observable_rotation=True)],
                    renderer='cpu-triangle-fixture-v1', context=None)
    return assets, capture, contract


class ReconstructionComponents(unittest.TestCase):
    def test_shape_error_is_independent_of_correct_pose(self):
        assets, capture, contract = fixture()
        wrong = deepcopy(assets)
        wrong['a0']['scene'] = box([.8, .3, .2], [.8, .2, .1])
        geometry = geometry_metrics(wrong['a0']['scene'], assets['a0']['scene'])
        pose, _ = motion_metrics(capture, capture, wrong, assets, contract,
                                  dict(reference_kind='synthetic_exact', times=[0., .5, 1.]), DEFAULT_SCALES)
        self.assertEqual(pose['score'], 1.)
        self.assertLess(geometry['score'], .5)
        self.assertAlmostEqual(geometry['dimension_error_m'][0], .4)

    def test_equivalent_retriangulation_has_zero_surface_error(self):
        original = box([1., 1., 1.], [.5]*3)
        mesh = original['meshes'][0]
        vertices = deepcopy(mesh['vertices'])
        faces = []
        for a, b, c in mesh['triangles']:
            center = len(vertices)
            vertices.append(np.mean(np.asarray(vertices)[[a, b, c]], axis=0).tolist())
            faces.extend([[a, b, center], [b, c, center], [c, a, center]])
        subdivided = mesh_scene(vertices, faces, [.5]*3)
        result = geometry_metrics(subdivided, original)
        self.assertLess(result['symmetric_surface_m'], 1e-12)
        self.assertEqual(result['score'], 1.)

    def test_translation_does_not_align_away_geometry_error(self):
        original = box([1., 1., 1.], [.5]*3)
        shifted = deepcopy(original)
        shifted['meshes'][0]['vertices'] = (np.asarray(shifted['meshes'][0]['vertices'])+[1., 0., 0.]).tolist()
        self.assertLess(geometry_metrics(shifted, original)['score'], .01)

    def test_time_reversal_penalizes_motion_and_temporal(self):
        assets, reference, contract = fixture()
        reversed_capture = deepcopy(reference)
        reversed_capture['bindings'][0]['translations'].reverse()
        motion, temporal = motion_metrics(reversed_capture, reference, assets, assets, contract,
                                           dict(reference_kind='synthetic_exact', times=[0., .25, .5, .75, 1.]), DEFAULT_SCALES)
        self.assertLess(motion['score'], .7)
        self.assertLess(temporal['score'], .01)

    def test_microsecond_motion_excursion_is_not_hidden_between_reference_times(self):
        assets, reference, contract = fixture()
        reference['bindings'][0]['translations'] = [[0., 0., .1]]*3
        submitted = deepcopy(reference)
        submitted['bindings'][0]['times'] = [0., .500001, .500002, .500003, 1.]
        submitted['bindings'][0]['translations'] = [[0., 0., .1], [0., 0., .1], [.5, 0., .1], [0., 0., .1], [0., 0., .1]]
        submitted['bindings'][0]['quaternions'] = [[1., 0., 0., 0.]]*5
        result = continuous_temporal_metrics(submitted, reference, assets, assets, contract,
                                             dict(times=[0., 1.]), DEFAULT_SCALES)
        self.assertLess(result['score'], 1.)
        self.assertGreater(result['targets']['t0']['velocity_max_m_s'], 400000)

    def test_fitted_motion_is_not_exact_ground_truth(self):
        assets, capture, contract = fixture()
        motion, temporal = motion_metrics(capture, capture, assets, assets, contract,
                                           dict(reference_kind='fitted_body', times=[0., 1.]), DEFAULT_SCALES)
        self.assertFalse(motion['available'])
        self.assertFalse(temporal['available'])

    def test_color_change_affects_rgb_but_not_shape_or_pose(self):
        assets, capture, contract = fixture()
        cam = camera('c0', 48, [1., -2., 1.])
        state = evaluate_animation(capture, assets, .5)
        rgb, _, ids = render(state, cam, 48)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            Image.fromarray(rgb).save(root/'rgb.png')
            Image.fromarray((ids == 0).astype('uint8')*255).save(root/'mask.png')
            scoring = dict(views=[dict(time=.5, camera_id='c0', camera=cam, rgb='rgb.png',
                                      target_masks={'t0': 'mask.png'}, split='novel_view_time', reference_kind='synthetic_exact')])
            exact, _ = appearance_metrics(capture, assets, contract, scoring, root, DEFAULT_SCALES, {})
            wrong = deepcopy(assets)
            wrong['a0']['scene']['materials'][0]['color'] = [.1, .2, .8]
            changed, _ = appearance_metrics(capture, wrong, contract, scoring, root, DEFAULT_SCALES, {})
            self.assertEqual(exact['score'], 1.)
            self.assertLess(changed['score'], .8)
            self.assertEqual(geometry_metrics(wrong['a0']['scene'], assets['a0']['scene'])['score'], 1.)
            self.assertIn('novel_view_time', changed['splits'])

    def test_real_image_is_not_scored_with_fixture_shader(self):
        assets, capture, contract = fixture()
        result, _ = appearance_metrics(capture, assets, contract,
                                        dict(views=[dict(reference_kind='reviewed_image')]), Path('.'), DEFAULT_SCALES, {})
        self.assertFalse(result['available'])

    def test_surrounding_appearance_is_separate_from_targets(self):
        assets, capture, contract = fixture()
        contract['context'] = box([3., 3., .02], [.4]*3)
        cam = camera('c0', 48, [1., -2., 1.])
        state = evaluate_animation(capture, assets, .5)
        rgb, depth, ids = render(state, cam, 48, contract['context'])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            Image.fromarray(rgb).save(root/'rgb.png')
            Image.fromarray((ids == 0).astype('uint8')*255).save(root/'mask.png')
            Image.fromarray(((ids == -1) & np.isfinite(depth)).astype('uint8')*255).save(root/'context.png')
            scoring = dict(context=dict(required=True), views=[dict(time=.5, camera=cam, rgb='rgb.png',
                          target_masks={'t0':'mask.png'}, context_mask='context.png', reference_kind='synthetic_exact')])
            exact, background = appearance_metrics(capture, assets, contract, scoring, root, DEFAULT_SCALES, {})
            changed = deepcopy(contract)
            changed['context']['materials'][0]['color'] = [.9]*3
            target_changed, background_changed = appearance_metrics(capture, assets, changed, scoring, root, DEFAULT_SCALES, {})
            self.assertEqual(exact['score'], target_changed['score'])
            self.assertEqual(background['score'], 1.)
            self.assertLess(background_changed['score'], .2)

    def test_interaction_missing_target_loses_credit(self):
        assets, capture, contract = fixture()
        capture['bindings'].append(binding('t1', 'a0', assets['a0'], [0., 1.], [[.4, 0., .1]]*2))
        states = evaluate_animation(capture, assets, .5)['targets']
        distance = surface_gap(states['t0'], states['t1'])
        scoring = dict(interactions=[dict(time=.5, targets=['t0','t1'], reference_kind='synthetic_exact', reference_distance_m=distance)])
        self.assertEqual(interaction_metrics(capture, assets, scoring, DEFAULT_SCALES)['score'], 1.)
        capture['bindings'].pop()
        self.assertEqual(interaction_metrics(capture, assets, scoring, DEFAULT_SCALES)['score'], 0.)

    def test_invalid_scales_and_reference_escape_are_rejected(self):
        with self.assertRaises(ValueError):
            credit(.1, 0.)
        with self.assertRaises(ValueError):
            _private_file(Path('/tmp/private'), '../outside.png')


class ConvexContacts(unittest.TestCase):
    def scene(self):
        assets = {'a0':asset(box([1.,1.,1.],[.5]*3))}
        capture = dict(version='d2-animation-v1',interval=[0.,1.],bindings=[
            binding('t0','a0',assets['a0'],[0.,1.],[[0.,0.,0.]]*2),
            binding('t1','a0',assets['a0'],[0.,.5,1.],[[2.,0.,0.],[1.,0.,0.],[1.,0.,0.]])])
        return assets,capture

    def test_touching_and_penetrating_meshes_have_different_signed_scores(self):
        assets, capture = self.scene()
        policy = build_interaction_policy(capture,assets,support_plane=(0.,0.,1.,.5))
        exact = contact_policy_metrics(capture,assets,policy)
        self.assertAlmostEqual(exact['score'],1.)
        self.assertLess(exact['max_penetration_m'],1e-9)
        overlap = deepcopy(capture)
        overlap['bindings'][1]['translations'][1:] = [[.8,0.,0.]]*2
        report = contact_policy_metrics(overlap,assets,policy)
        self.assertAlmostEqual(report['excess_penetration_m'],.2)
        self.assertLess(report['penetration_score'],.001)

    def test_delayed_contact_loses_timing_credit(self):
        assets,capture = self.scene()
        policy = build_interaction_policy(capture,assets,support_plane=(0.,0.,1.,.5))
        late = deepcopy(capture)
        late['bindings'][1]['times'] = [0.,.7,1.]
        report = contact_policy_metrics(late,assets,policy)
        self.assertLess(report['timing_soft_f1'],.001)
        self.assertGreater(report['timing_matches'][0]['error_s'],.19)
        self.assertEqual(report['penetration_score'],1.)

    def test_missing_contact_target_is_scored_without_credit_for_absent_collider(self):
        assets,capture = self.scene()
        policy = build_interaction_policy(capture,assets,support_plane=(0.,0.,1.,.5))
        missing = deepcopy(capture); missing['bindings'].pop()
        report = contact_policy_metrics(missing,assets,policy)
        self.assertTrue(report['available'])
        self.assertEqual(report['missing_targets'], ['t1'])
        self.assertEqual(report['missing_events'], 1)
        self.assertEqual(report['timing_soft_f1'], 0.)
        self.assertEqual(report['penetration_score'], .5)
        self.assertEqual(report['support_score'], .5)
        self.assertAlmostEqual(report['score'], 1/3)
        missing['bindings'] = []
        empty = contact_policy_metrics(missing,assets,policy)
        self.assertEqual(empty['score'], 0.)
        self.assertEqual(empty['penetration_score'], 0.)

    def test_empty_submission_gets_no_noevent_success_credit(self):
        assets,capture = self.scene()
        capture['bindings'][1]['translations'] = [[2.,0.,0.]]*3
        policy = build_interaction_policy(capture,assets,support_plane=(0.,0.,1.,.5))
        self.assertEqual(policy['reference_events'], [])
        capture['bindings'] = []
        report = contact_policy_metrics(capture,assets,policy)
        self.assertEqual(report['timing_soft_f1'], 0.)
        self.assertEqual(report['score'], 0.)

    def test_open_and_concave_meshes_are_not_silently_hullified(self):
        from caesrbench.domains.reconstruction_geometry import validate_closed_convex
        closed = box([1.,1.,1.],[.5]*3)
        self.assertAlmostEqual(validate_closed_convex(closed)['volume_m3'],1.)
        opened = deepcopy(closed)
        opened['meshes'][0]['triangles'].pop()
        with self.assertRaises(ValueError):
            validate_closed_convex(opened)
        concave = deepcopy(closed)
        concave['meshes'][0]['vertices'][6] = [.1,.1,.1]
        with self.assertRaises(ValueError):
            validate_closed_convex(concave)

    def test_contact_scan_budget_is_enforced(self):
        assets,capture = self.scene()
        policy = build_interaction_policy(capture,assets,support_plane=(0.,0.,1.,.5))
        policy['max_scan_samples'] = 2
        with self.assertRaises(InvalidSubmissionError):
            contact_policy_metrics(capture,assets,policy)

    def test_fast_articulated_kinematics_matches_mesh_playback(self):
        assets,capture,_ = fixture()
        rest = np.eye(4); child = np.eye(4); child[0,3] = .1
        assets['a0']['rig'] = dict(backend='linear-blend-skinning-v1',joints=[
            dict(name='root',parent=-1,rest=rest.tolist(),kind='fixed',axis=[0.,0.,1.],limits=None),
            dict(name='hinge',parent=0,rest=child.tolist(),kind='revolute',axis=[0.,0.,1.],limits=[-3.,3.])],
            weights=[[1.,0.]]*4+[[0.,1.]]*4)
        capture['bindings'][0]['joints'] = {'hinge':[0.,.5,1.]}
        expected = evaluate_animation(capture,assets,.723)['targets']['t0']['joint_positions']
        actual = pose_states(capture,assets,.723)['t0']['joint_positions']
        for name in expected:
            np.testing.assert_allclose(actual[name],expected[name],atol=1e-12)


class ReconstructionIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from caesrbench.tasks.d2_reconstruction.synthetic import prepare_case
        cls.folder = tempfile.TemporaryDirectory()
        cls.base = Path(cls.folder.name)/'base'
        prepare_case(cls.base, resolution=32, renderer='cpu-triangle-fixture-v1')
        cls.reference = json.loads((cls.base/'private/reference_assets.json').read_text())
        for record in cls.reference.values():
            record.setdefault('rig', None)
        cls.submission = dict(version='d2-reconstruction-v1', assets=cls.reference,
                              animation=json.loads((cls.base/'private/reference_capture.json').read_text()), context=None)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def setUp(self):
        self.case = Path(self.folder.name)/self._testMethodName
        shutil.copytree(self.base, self.case)

    def test_exact_reference_is_perfect_but_fixture_remains_unqualified(self):
        report = evaluate(self.submission, self.case)
        self.assertAlmostEqual(report['overall_score'], 100.)
        self.assertFalse(report['qualified'])
        self.assertEqual(report['score_status'], 'engineering')
        self.assertTrue(report['world_surface_diagnostics']['available'])

    def test_invalid_submission_is_distinct_from_broken_reference(self):
        invalid = deepcopy(self.submission)
        invalid['assets']['a0']['sha256'] = '0'*64
        with self.assertRaises(InvalidSubmissionError):
            evaluate(invalid, self.case)
        path = self.case/'private/reference_assets.json'
        reference = json.loads(path.read_text())
        reference['a0']['sha256'] = '0'*64
        path.write_text(json.dumps(reference))
        with self.assertRaises(InvalidCaseError):
            evaluate(invalid, self.case)

    def test_missing_reviewed_geometry_blocks_overall(self):
        path = self.case/'private/scoring.json'
        scoring = json.loads(path.read_text())
        for record in scoring['geometry'].values():
            record['reference_kind'] = 'fitted_unreviewed'
        path.write_text(json.dumps(scoring))
        report = evaluate(self.submission, self.case)
        self.assertIsNone(report['overall_score'])
        self.assertIn('geometry', report['missing_components'])

    def test_public_private_target_weight_mismatch_rejects_case(self):
        path = self.case/'public/scoring_policy.json'
        scoring = json.loads(path.read_text())
        scoring['motion']['target_weights'] = {'t0':.6,'t1':.2,'t2':.2}
        path.write_text(json.dumps(scoring))
        with self.assertRaises(InvalidCaseError):
            evaluate({}, self.case)

    def test_fast_rigid_pose_path_matches_trusted_mesh_playback(self):
        time = .723
        expected = evaluate_animation(self.submission['animation'], self.reference, time)['targets']
        actual = pose_states(self.submission['animation'], self.reference, time)
        for target in expected:
            for field in ('translation', 'quaternion', 'joints', 'joint_positions'):
                self.assertEqual(actual[target][field], expected[target][field])


if __name__ == '__main__':
    unittest.main()
