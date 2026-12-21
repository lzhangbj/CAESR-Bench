"""Strict bounded numeric geometry input; native scenes never enter scoring."""
from pathlib import Path
import zipfile
import numpy as np
from caesrbench.domains.d13_native_scene import surface_triangle_mask

from caesrbench.domains.scene_limits import CAPTURE_BYTES
MAX_BYTES = CAPTURE_BYTES
EVALUATOR_VERSION = 'd1.3-zero-area-surface-v1'


def read_geometry(path, *, diagnostics=None):
    """Read bounded geometry, omitting exactly zero-area triangulation remnants.

    Preserve the two-array return API. An optional dictionary receives cleanup
    counts only after the complete archive and every surface pass validation.
    """
    try:
        return _read_geometry(path, diagnostics=diagnostics)
    except (zipfile.BadZipFile, EOFError, NotImplementedError, RuntimeError) as error:
        raise ValueError('Invalid numeric geometry archive') from error


def _read_geometry(path, *, diagnostics=None):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError('Numeric geometry file bounds')
    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
        if len(entries) != 2 or {e.filename for e in entries} != {'vertices.npy', 'triangles.npy'}:
            raise ValueError('Numeric geometry member inventory')
        if sum(e.file_size for e in entries) > MAX_BYTES:
            raise ValueError('Expanded numeric geometry exceeds budget')
        for entry in entries:
            with archive.open(entry) as f:
                version = np.lib.format.read_magic(f)
                if version == (1, 0):
                    shape, order, dtype = np.lib.format.read_array_header_1_0(f, max_header_size=4096)
                elif version == (2, 0):
                    shape, order, dtype = np.lib.format.read_array_header_2_0(f, max_header_size=4096)
                else:
                    raise ValueError('Unsupported numeric geometry encoding')
                expected = np.dtype('float64' if entry.filename == 'vertices.npy' else 'int32')
                if (len(shape) != 2 or shape[1] != 3 or shape[0] < 1 or order or dtype != expected
                        or shape[0]*3*dtype.itemsize + f.tell() != entry.file_size):
                    raise ValueError('Numeric geometry header/expanded length mismatch')
    with np.load(path, allow_pickle=False) as data:
        vertices, faces = data['vertices'], data['triangles']
    if len(vertices) < 3 or not np.isfinite(vertices).all() or faces.min() < 0 or faces.max() >= len(vertices):
        raise ValueError('Invalid numeric geometry values')
    keep, cleanup = surface_triangle_mask(vertices, faces)
    if diagnostics is not None:
        diagnostics.update(cleanup)
    if cleanup['removed_zero_area_triangles']:
        faces = faces[keep]
    return vertices, faces
