"""Bounded numeric depth transport and fixed scan-derived support for D1.3."""
from pathlib import Path
import zipfile
import numpy as np
from PIL import Image
from ..d1_common.metrics import relative_depth


def read_depth(path, width, height):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > width*height*16+65536:
        raise ValueError('Depth file bounds')
    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
        if len(entries) != 3 or {e.filename for e in entries} != {'depth.npy','silhouette.npy','instance_index.npy'}:
            raise ValueError('Unexpected depth pass members')
        for entry in entries:
            if entry.file_size > width*height*8+4096:
                raise ValueError('Depth expanded size bound')
            with archive.open(entry) as stream:
                version = np.lib.format.read_magic(stream)
                if version == (1,0):
                    shape, fortran, dtype = np.lib.format.read_array_header_1_0(stream)
                elif version == (2,0):
                    shape, fortran, dtype = np.lib.format.read_array_header_2_0(stream)
                else:
                    raise ValueError('Unsupported depth encoding')
            if shape != (height,width) or fortran or dtype.hasobject or dtype.kind not in 'bfi':
                raise ValueError('Invalid depth header')
            expected={'depth.npy':np.dtype('float32'),'silhouette.npy':np.dtype('bool'),'instance_index.npy':np.dtype('int32')}
            if dtype != expected[entry.filename]:
                raise ValueError('Invalid depth pass dtype')
    with np.load(path,allow_pickle=False) as data:
        depth = data['depth']
    if not np.isfinite(depth).all() or (depth < 0).any():
        raise ValueError('Invalid predicted depth')
    return depth


def score_depth(reference_depth, reference_valid, supported_photo_mask, prediction, *, scale):
    ref, valid = np.asarray(reference_depth), np.asarray(reference_valid)
    if valid.dtype != np.bool_ or valid.shape != ref.shape:
        raise ValueError('Invalid scan-derived depth validity')
    # Conservative high-resolution reference mask already excludes scan holes,
    # uncertain edges/privacy pixels and requires two-input-view support.
    mask = np.asarray(supported_photo_mask, bool)
    supported = np.asarray(Image.fromarray(mask).resize((ref.shape[1],ref.shape[0]),Image.Resampling.NEAREST),bool)
    result = relative_depth(ref,prediction,valid & supported,scale=scale)
    result.update(reference='scan-derived axial depth; not independent sensor ground truth',
                  policy='reliable-scan-and-fixed-input-supported-mask-v1')
    return result
