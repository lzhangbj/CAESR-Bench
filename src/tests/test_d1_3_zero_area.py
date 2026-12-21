"""Zero-area remnants must not invalidate an otherwise measurable native scene."""
import hashlib
import json

import numpy as np
from PIL import Image
import pytest

from caesrbench.tasks.d1_3_rigid_objects.numeric_geometry import read_geometry


def archive(path, vertices=None, faces=None):
    if vertices is None:
        vertices = np.array([[0., 0, 0], [1, 0, 0], [0, 1, 0]])
    if faces is None:
        faces = np.array([[0, 1, 2]], dtype=np.int32)
    np.savez_compressed(path, vertices=vertices, triangles=faces)
    return vertices, faces


def test_mixed_faces_filter_only_exact_zero_and_preserve_archive(tmp_path):
    path = tmp_path/'geometry.npz'
    vertices, faces = archive(path, faces=np.array([[0, 0, 1], [0, 1, 2], [2, 1, 0]], np.int32))
    original = path.read_bytes()
    diagnostics = {}
    actual_vertices, actual_faces = read_geometry(path, diagnostics=diagnostics)
    np.testing.assert_array_equal(actual_vertices, vertices)
    np.testing.assert_array_equal(actual_faces, faces[1:])
    assert actual_faces.dtype == np.int32
    assert path.read_bytes() == original
    assert diagnostics == dict(input_triangles=3, retained_triangles=2,
                               removed_zero_area_triangles=1,
                               policy='omit_exact_zero_area_faces_no_epsilon')


def test_clean_arrays_and_tuple_api_unchanged(tmp_path):
    path = tmp_path/'geometry.npz'
    vertices, faces = archive(path)
    result = read_geometry(path)
    assert isinstance(result, tuple) and len(result) == 2
    np.testing.assert_array_equal(result[0], vertices)
    np.testing.assert_array_equal(result[1], faces)
    diagnostics = {}
    read_geometry(path, diagnostics=diagnostics)
    assert diagnostics['removed_zero_area_triangles'] == 0


@pytest.mark.parametrize('scale', [1e-12, 1e-100])
def test_tiny_nonzero_faces_are_retained_without_epsilon(tmp_path, scale):
    path = tmp_path/'geometry.npz'
    vertices = np.array([[0., 0, 0], [scale, 0, 0], [0, scale, 0]])
    archive(path, vertices=vertices)
    diagnostics = {}
    _, faces = read_geometry(path, diagnostics=diagnostics)
    assert faces.tolist() == [[0, 1, 2]]
    assert diagnostics['removed_zero_area_triangles'] == 0


@pytest.mark.parametrize('faces', [[[0, 0, 1]], [[0, 1, 0], [2, 2, 2]]])
def test_all_degenerate_rejected_without_success_diagnostics(tmp_path, faces):
    path = tmp_path/'geometry.npz'
    archive(path, faces=np.array(faces, np.int32))
    diagnostics = {}
    with pytest.raises(ValueError, match='No nonzero-area'):
        read_geometry(path, diagnostics=diagnostics)
    assert diagnostics == {}


@pytest.mark.parametrize('bad', [np.nan, np.inf, -np.inf])
def test_nonfinite_vertex_rejected_even_on_removed_face(tmp_path, bad):
    path = tmp_path/'geometry.npz'
    vertices = np.array([[0., 0, 0], [1, 0, 0], [0, 1, 0], [bad, 0, 0]])
    archive(path, vertices, np.array([[0, 1, 2], [3, 3, 3]], np.int32))
    with pytest.raises(ValueError, match='Invalid numeric geometry values'):
        read_geometry(path)


@pytest.mark.parametrize('bad_face', [[-1, -1, -1], [3, 3, 3]])
def test_bad_indices_not_hidden_by_zero_area_filter(tmp_path, bad_face):
    path = tmp_path/'geometry.npz'
    archive(path, faces=np.array([[0, 1, 2], bad_face], np.int32))
    with pytest.raises(ValueError, match='Invalid numeric geometry values'):
        read_geometry(path)


def test_nonfinite_cross_product_rejected(tmp_path):
    path = tmp_path/'geometry.npz'
    archive(path, vertices=np.array([[0., 0, 0], [1e308, 0, 0], [0, 1e308, 0]]))
    with pytest.raises(ValueError, match='Nonfinite submitted triangle surface area'):
        read_geometry(path)


def test_filter_counts_across_chunk_boundary(tmp_path):
    path = tmp_path/'geometry.npz'
    faces = np.tile(np.array([[0, 1, 2]], np.int32), (65538, 1))
    faces[[0, 65535, 65536, 65537]] = [0, 0, 1]
    archive(path, faces=faces)
    diagnostics = {}
    _, actual = read_geometry(path, diagnostics=diagnostics)
    assert len(actual) == 65534
    assert diagnostics['removed_zero_area_triangles'] == 4


def test_cleanup_diagnostics_survive_alignment_and_final_score(tmp_path, monkeypatch):
    from caesrbench.tasks.d1_3_rigid_objects import native_judge, full_scene, scoring, depth, readiness
    from caesrbench.tasks.d1_common import metrics

    case = tmp_path/'case'; private = case/'private'; private.mkdir(parents=True)
    inspection = tmp_path/'inspection'; inspection.mkdir()
    plan = tmp_path/'plan'; renders = tmp_path/'renders'; renders.mkdir()
    camera = dict(id='hidden', width=12, height=12, fx=10., fy=10., cx=6., cy=6.,
                  skew=0., distortion=[0.]*5, world_from_camera=np.eye(4).tolist(),
                  image='private/reference.png', mask='private/mask.png',
                  geometry_auxiliary='private/depth.npz')
    meta = dict(cameras=dict(inputs=[], hidden=[camera]), objects=[], support_profile=dict(map_max_edge=12))
    (private/'reference.json').write_text(json.dumps(meta))
    vertices, _ = archive(inspection/'geometry.npz', faces=np.array([[0, 0, 1], [0, 1, 2]], np.int32))
    receipt = dict(cameras=[], scene_sha256='scene',
                   geometry_sha256=hashlib.sha256((inspection/'geometry.npz').read_bytes()).hexdigest())
    (inspection/'receipt.json').write_text(json.dumps(receipt))
    monkeypatch.setattr(native_judge, 'load_reference', lambda _: (meta, {}))
    observed = []
    def register(v, f, *_):
        observed.append(f.copy())
        return dict(rotation=np.eye(3).tolist(), translation=[0., 0., 0.], scale=1.)
    def geometry(v, f, *_):
        observed.append(f.copy())
        return dict(mean_fscore=1.)
    monkeypatch.setattr(native_judge, 'register', register)
    monkeypatch.setattr(native_judge, 'geometry_score', geometry)
    monkeypatch.setattr(native_judge, 'camera_diagnostics', lambda *_: {})
    native_judge.align(case, inspection, plan)
    record = json.loads((plan/'alignment.json').read_text())
    assert record['geometry_cleanup']['removed_zero_area_triangles'] == 1
    assert record['geometry'] == dict(mean_fscore=1.)
    assert len(observed) == 2 and all(f.tolist() == [[0, 1, 2]] for f in observed)

    Image.new('RGB', (12, 12), 'white').save(private/'reference.png')
    Image.new('L', (12, 12), 255).save(private/'mask.png')
    Image.new('RGB', (12, 12), 'white').save(renders/'hidden.png')
    np.savez(private/'depth.npz', depth=np.ones((12, 12)), valid=np.ones((12, 12), bool),
             labels=np.full((12, 12), -1, np.int32))
    (renders/'hidden.depth.npz').write_bytes(b'mocked validated depth')
    sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    row = dict(id='hidden', rgb_sha256=sha(renders/'hidden.png'),
               depth_sha256=sha(renders/'hidden.depth.npz'), depth_width=12, depth_height=12)
    (renders/'receipt.json').write_text(json.dumps(dict(scene_sha256='scene', views=[row])))
    monkeypatch.setattr(metrics, 'measure_appearance', lambda *_args, **_kwargs:
                        dict(rgb_mae=0., ssim=1., lpips=dict(value=0.)))
    monkeypatch.setattr(native_judge, 'compare', lambda *_: dict(rgb_mae=0.))
    monkeypatch.setattr(depth, 'read_depth', lambda *_: np.ones((12, 12)))
    monkeypatch.setattr(depth, 'score_depth', lambda *_args, **_kwargs: dict(score=1., pixels=144))
    monkeypatch.setattr(full_scene, 'appearance_inventory', lambda _: ([], {}))
    monkeypatch.setattr(readiness, 'status', lambda _: dict(ready=True))
    monkeypatch.setattr(scoring, 'summarize', lambda *_: dict(score=100.))
    report = native_judge.score(case, renders, plan, tmp_path/'score')
    assert report['geometry_cleanup'] == record['geometry_cleanup']
    assert report['engineering_composite']['score'] == 100.
