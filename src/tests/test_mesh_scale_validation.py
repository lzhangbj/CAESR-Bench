"""Valid triangle units must not become an accidental minimum scene scale."""
import numpy as np
import pytest

from caesrbench.domains.mesh_scene import validate_capture
from test_d1_static_common import capture


@pytest.mark.parametrize('scale', [1e-8, 1e-4, 1., 1e4])
def test_geometry_validity_is_independent_of_uniform_units(scale):
    scene = capture()
    for mesh in scene['meshes']:
        mesh['vertices'] = (np.asarray(mesh['vertices'])*scale+[20., -30., 1.7]).tolist()
    validate_capture(scene, ['a', 'b'], shared_intrinsics=False)


@pytest.mark.parametrize('scale', [1e-8, 1., 1e4])
def test_collinear_triangles_remain_invalid_at_every_scale(scale):
    scene = capture()
    for mesh in scene['meshes']:
        mesh['vertices'][2] = [1., 0., 0.]
        mesh['vertices'] = (np.asarray(mesh['vertices'])*scale).tolist()
    with pytest.raises(ValueError, match='Degenerate triangle'):
        validate_capture(scene, ['a', 'b'], shared_intrinsics=False)


def test_nonfinite_area_arithmetic_remains_invalid():
    scene = capture()
    scene['meshes'][0]['vertices'][1][0] = 1e308
    with pytest.raises(ValueError, match='nonfinite geometric arithmetic'):
        validate_capture(scene, ['a', 'b'], shared_intrinsics=False)
