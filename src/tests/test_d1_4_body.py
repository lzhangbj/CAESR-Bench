"""SMPL-X artifact and frozen-transform/person coverage regression tests."""
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest

import numpy as np

from caesrbench.tasks.d1_4_multi_human.body import (
    SCHEMA_VERSION, MODEL_RELEASE, IMPLEMENTATION, MODEL_HASHES,
    default_record, validate_artifact, load_artifact, evaluate_bodies, regenerate_bodies, scene_body_consistency,
)


def artifact(*people):
    return dict(schema_version=SCHEMA_VERSION, model_release=MODEL_RELEASE,
                implementation=IMPLEMENTATION, bodies=[default_record(p) for p in people])


class BodyContractTests(unittest.TestCase):
    def test_groups_and_strict_data_schema(self):
        valid = artifact('left', 'right')
        validate_artifact(valid, ['left', 'left', 'right', None])
        for groups in [['left'], ['left', 'right', 'extra']]:
            with self.assertRaises(ValueError):
                validate_artifact(valid, groups)
        for key, value in [('model_id', '../model'), ('model_sha256', 'wrong'),
                           ('scene_scale', 0), ('scene_scale', True),
                           ('betas', [float('nan')]*10), ('vertices', [[0, 0, 0]]),
                           ('body_pose', [0]*63), ('translation', ['0', '1', '2'])]:
            bad = copy.deepcopy(valid)
            bad['bodies'][0][key] = value
            with self.subTest(key=key, value=str(value)[:30]), self.assertRaises(ValueError):
                validate_artifact(bad)
        valid['bodies'][1]['person_id'] = 'left'
        with self.assertRaises(ValueError):
            validate_artifact(valid)

    def test_equivalent_rotations_and_arbitrary_positive_scale_allowed(self):
        valid = artifact('p')
        valid['bodies'][0]['global_orient'] = [0, 400*np.pi, 0]
        valid['bodies'][0]['scene_scale'] = 1e-15
        validate_artifact(valid)

    def test_duplicate_json_keys_and_allowance(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'bodies.json'
            path.write_text('{"bodies":[],"bodies":[]}')
            with self.assertRaises(ValueError):
                load_artifact(path)
            path.write_bytes(b' '*(2*1024*1024+1))
            with self.assertRaises(ValueError):
                load_artifact(path)

    def test_assignment_coverage_shift_and_mapping_gate(self):
        reference = np.zeros((2, 24, 3))
        reference[1, :, 0] = 2
        predicted = [dict(person_id='b', joints=reference[0]), dict(person_id='a', joints=reference[1])]
        identity = dict(rotation=np.eye(3), translation=np.zeros(3), scale=1)
        result = evaluate_bodies(predicted, reference, identity)
        self.assertEqual(result['diagnostic_mean_common_joint_error_mm'], 0)
        self.assertIsNone(result['mean_common_joint_error_mm'])
        self.assertEqual(result['matches'][0]['reference_index'], 1)
        missing = evaluate_bodies(predicted[:1], reference, identity)
        self.assertEqual(missing['matched_reference_coverage'], .5)
        self.assertEqual(missing['missing_people'], 1)
        shifted = copy.deepcopy(predicted)
        shifted[0]['joints'] = shifted[0]['joints'] + [0, .1, 0]
        result = evaluate_bodies(shifted, reference, identity, mapping_qualified=True)
        self.assertAlmostEqual(result['mean_common_joint_error_mm'], 50)
        self.assertAlmostEqual(result['pairwise_pelvis_displacement_error_mm'], 100)
        self.assertEqual(evaluate_bodies([], reference, identity)['missing_people'], 2)
        extra = predicted+[dict(person_id='extra', joints=reference[0]+[0, 10, 0])]
        self.assertAlmostEqual(evaluate_bodies(extra, reference, identity)['person_count_precision'], 2/3)

    def test_only_frozen_scene_similarity_applied(self):
        rng = np.random.default_rng(99)
        reference = rng.normal(size=(2, 24, 3))
        rotation = np.array([[0, -1, 0], [1, 0, 0], [0, 0, 1]])
        translation = np.array([3, -2, 1])
        scale = 3
        local = (reference-translation)@rotation/scale
        prediction = [dict(person_id=str(i), joints=j) for i, j in enumerate(local)]
        result = evaluate_bodies(prediction, reference, dict(rotation=rotation, translation=translation, scale=scale), mapping_qualified=True)
        self.assertLess(result['mean_common_joint_error_mm'], 1e-9)
        with self.assertRaises(ValueError):
            evaluate_bodies(prediction, reference, dict(rotation=-np.eye(3), translation=translation, scale=scale))

    def test_scene_consistency_exposes_body_shift_and_group_swap(self):
        mesh = dict(vertices=[[0, 0, 0], [1, 0, 0], [0, 1, 0]], triangles=[[0, 1, 2]])
        other = dict(vertices=(np.asarray(mesh['vertices'])+[0, 0, 10]).tolist(), triangles=mesh['triangles'])
        capture = dict(meshes=[mesh, other])
        bodies = [dict(person_id='a', vertices=np.asarray(mesh['vertices'])),
                  dict(person_id='b', vertices=np.asarray(other['vertices']))]
        correct = scene_body_consistency(bodies, capture, ['a', 'b'])
        swapped = scene_body_consistency(bodies, capture, ['b', 'a'])
        self.assertLess(correct['people'][0]['mesh_to_body_vertex_mean_mm'], 1000)
        self.assertGreater(swapped['people'][0]['mesh_to_body_vertex_mean_mm'], 10000)
        self.assertIsNone(correct['exposed_skin_agreement'])
        shifted = copy.deepcopy(bodies)
        shifted[0]['vertices'] = shifted[0]['vertices']+[0, 0, 5]
        self.assertGreater(scene_body_consistency(shifted, capture, ['a', 'b'])['people'][0]['mesh_to_body_vertex_mean_mm'], 5000)

    def test_large_json_integers_use_bounded_float_arithmetic(self):
        # JSON integers above int64 used to become NumPy object arrays and raise
        # TypeError outside the judge's numeric-artifact failure handling.
        from caesrbench.domains.smplx_numpy import _forward_numpy
        record = default_record('p')
        record['betas'][0] = 10**30
        record['body_pose'][0][0] = 10**30
        validate_artifact(dict(schema_version=SCHEMA_VERSION, model_release=MODEL_RELEASE,
                               implementation=IMPLEMENTATION, bodies=[record]))
        model = dict(v_template=np.zeros((3, 3)), shapedirs=np.zeros((3, 3, 20)),
                     J_regressor=np.zeros((55, 3)), posedirs=np.zeros((3, 3, 486)),
                     kintree_table=np.zeros((2, 55), dtype=int), weights=np.ones((3, 55))/55)
        vertices, joints = _forward_numpy(record, model)
        self.assertTrue(np.isfinite(vertices).all())
        self.assertTrue(np.isfinite(joints).all())
        self.assertEqual(vertices.dtype, np.float64)

    def test_model_hash_verified_before_loading(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory)/'SMPLX_NEUTRAL.npz').write_bytes(b'untrusted model')
            with self.assertRaisesRegex(ValueError, 'hash mismatch'):
                regenerate_bodies(artifact('p'), directory)

    @unittest.skipUnless(os.environ.get('D14_MODEL_DIR'), 'Licensed model integration test is opt-in')
    def test_numpy_against_official_models(self):
        import smplx
        import torch
        root = Path(os.environ['D14_MODEL_DIR'])
        rng = np.random.default_rng(333)
        for gender in MODEL_HASHES:
            payload = artifact('p')
            record = default_record('p', gender)
            for key in ('betas', 'expression', 'body_pose', 'left_hand_pose', 'right_hand_pose', 'jaw_pose', 'leye_pose', 'reye_pose', 'global_orient'):
                record[key] = rng.normal(0, .2, np.asarray(record[key]).shape).tolist()
            record['scene_scale'] = 1.7
            record['translation'] = [.3, -.2, .7]
            payload['bodies'] = [record]
            actual = regenerate_bodies(payload, root)[0]
            model = smplx.SMPLX(str(root/f'SMPLX_{gender.upper()}.npz'), gender=gender,
                               use_pca=False, flat_hand_mean=True, num_betas=10, num_expression_coeffs=10)
            kwargs = {key: torch.tensor(np.asarray(record[key]).reshape(1, -1), dtype=torch.float32)
                      for key in ('betas', 'expression', 'body_pose', 'left_hand_pose', 'right_hand_pose', 'jaw_pose', 'leye_pose', 'reye_pose', 'global_orient')}
            with torch.no_grad():
                expected = model(**kwargs, transl=torch.zeros((1, 3)))
            for key in ('vertices', 'joints'):
                truth = getattr(expected, key)[0].numpy()[:len(actual[key])]*record['scene_scale']+record['translation']
                with self.subTest(gender=gender, output=key):
                    np.testing.assert_allclose(actual[key], truth, atol=3e-6, rtol=1e-5)


if __name__ == '__main__':
    unittest.main()
