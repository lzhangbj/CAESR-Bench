"""Observed-space semantics, including occlusion and extra-geometry loopholes."""
import copy

import numpy as np
import pytest

from caesrbench.tasks.d1_2_complex_object.observed_region import ObservedRegion, soft_f


@pytest.fixture
def reference(tmp_path):
    (tmp_path/'private').mkdir()
    foreground = np.zeros((32, 32), bool)
    foreground[12:20, 12:20] = True
    depth = np.where(foreground, 2., 0.)
    np.savez(tmp_path/'private/input.npz', depth=depth, silhouette=foreground)
    camera = dict(auxiliary='private/input.npz', width=32, height=32,
                  fx=8., fy=8., cx=16., cy=16., world_from_camera=np.eye(4).tolist())
    return tmp_path, dict(normalization_scale=1., cameras=dict(inputs=[camera, copy.deepcopy(camera)],
                                                             hidden=[{'auxiliary': 'must-not-be-read'}]))


def test_surface_free_space_occlusion_background_and_outside(reference):
    root, meta = reference
    region = ObservedRegion(root, meta)
    eligible, outside = region.classify([[0, 0, 2], [0, 0, 1], [0, 0, 3],
                                         [2, 0, 2], [100, 0, 2], [0, 0, -2]])
    assert eligible.tolist() == [True, True, False, True, True, True]
    assert outside.tolist() == [False, False, False, False, True, True]


def test_fixed_depth_band_and_raster_boundary_guard(reference):
    root, meta = reference
    region = ObservedRegion(root, meta)
    eligible, _ = region.classify([[0, 0, 2.002], [0, 0, 2.003],
                                   [1., 0, 2.], [.5, 0, 1.]])
    assert eligible.tolist() == [True, False, False, True]


def test_occluded_surface_is_unknown_but_visible_and_remote_extras_lose_credit():
    rd = np.array([0., .01])
    def score(pd, eligible, outside):
        return soft_f(np.array(pd), rd, np.array(eligible), np.array(outside), [.01])[0]
    baseline = score([0.], [True], [False])
    assert score([0., 100.], [True, False], [False, False]) == baseline
    visible_extra = score([0., 100.], [True, True], [False, False])
    remote_extra = score([0., 0.], [True, True], [False, True])
    assert visible_extra[0] == .5 and remote_extra[0] == .5
    assert visible_extra[2] < baseline[2] and remote_extra[2] < baseline[2]
    assert score([0.], [False], [False])[2] == 0.


def test_hidden_views_do_not_define_region(reference):
    root, meta = reference
    before = ObservedRegion(root, meta).classify([[0, 0, 3]])
    meta['cameras']['hidden'] = []
    after = ObservedRegion(root, meta).classify([[0, 0, 3]])
    for a, b in zip(before, after):
        np.testing.assert_array_equal(a, b)


def test_invalid_reference_and_query_fail_closed(reference):
    root, meta = reference
    with pytest.raises(ValueError, match='queries'):
        ObservedRegion(root, meta).classify([[np.nan, 0, 2]])
    meta['cameras']['inputs'][0]['auxiliary'] = '../elsewhere.npz'
    with pytest.raises(ValueError, match='Unsafe'):
        ObservedRegion(root, meta)


def test_planar_candidates_follow_geometry_under_rotation_translation_and_scale():
    from scipy.spatial.transform import Rotation
    from caesrbench.tasks.d1_2_complex_object.registration import planar_frames
    x, y = np.meshgrid(np.linspace(-2, 2, 15), np.linspace(-1, 1, 12))
    points = np.column_stack((x.ravel(), y.ravel(), np.zeros(x.size)))
    normals = np.tile([0., 0., 1.], (len(points), 1))
    rotation = Rotation.from_rotvec([.9, .4, -.3]).as_matrix()
    translation = np.array([-20., 15., 8.])
    base = planar_frames(points, normals, 5.)
    changed = planar_frames(points@rotation.T*3.4+translation, normals@rotation.T, 17.)
    assert len(base) == len(changed) == 1
    center, frame, radius = base[0]
    moved_center, moved_frame, moved_radius = changed[0]
    np.testing.assert_allclose(moved_center, rotation@center*3.4+translation)
    np.testing.assert_allclose(np.abs(moved_frame.T@rotation@frame), np.eye(3), atol=1e-12)
    assert moved_radius == pytest.approx(radius*3.4)
    assert np.linalg.det(moved_frame) == pytest.approx(1.)
