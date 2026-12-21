"""Standalone, public-safe data checks shared by isolated numerical stages.

This file is copied into stage/public bundles; it contains no reference data.
"""
from pathlib import Path
import math
import zipfile
import zlib
import lzma
import numpy as np


class InvalidOutput(ValueError):
    """Candidate-owned data violate the public contract; no infrastructure retry."""


class ReferenceError(RuntimeError):
    """Trusted data are unavailable/invalid; abort evaluation rather than score zero."""


def numeric_npz(path, shapes, *, max_bytes=32 * 1024**2,
                optional_shapes=None, preserve_dtype=False, dtype_kinds='fiu',
                exact_dtype=None):
    """Check ZIP members and exact NPY sizes before allocating numeric arrays.

    shapes maps keys to fixed shapes or shape predicates. Predicates run on the
    parsed header, and every accepted array remains bounded by max_bytes.
    """
    path = Path(path)
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > max_bytes:
            raise ValueError('Missing, linked or oversized output')
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            expected = {k + '.npy' for k in shapes}
            optional_shapes = optional_shapes or {}
            allowed = expected | {k + '.npy' for k in optional_shapes}
            names = set(archive.namelist())
            if len(infos) != len(names) or not expected <= names or not names <= allowed:
                raise ValueError('Unexpected, duplicate or missing NPZ members')
            if sum(i.file_size for i in infos) > max_bytes:
                raise ValueError('Expanded NPZ exceeds byte limit')
            if any(i.flag_bits & 1 or i.compress_type not in
                   (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA)
                   for i in infos):
                raise ValueError('Encrypted or unsupported ZIP member')
            selected = dict(shapes, **{key: value for key, value in optional_shapes.items()
                                      if key + '.npy' in names})
            for key, required in selected.items():
                info = archive.getinfo(key + '.npy')
                with archive.open(info) as stream:
                    version = np.lib.format.read_magic(stream)
                    readers = {(1, 0): np.lib.format.read_array_header_1_0,
                               (2, 0): np.lib.format.read_array_header_2_0}
                    if version not in readers:
                        raise ValueError('Unsupported NPY version')
                    shape, _, dtype = readers[version](stream)
                    matches = required(shape) if callable(required) else shape == required
                    size = math.prod(shape) * dtype.itemsize
                    if (not matches or dtype.kind not in dtype_kinds or dtype.hasobject or
                            (exact_dtype is not None and dtype != np.dtype(exact_dtype)) or
                            any(n < 0 for n in shape) or size > max_bytes or
                            stream.tell() + size != info.file_size):
                        raise ValueError('Invalid NPY shape, dtype or byte length: ' + key)
            with np.load(path, allow_pickle=False) as arrays:
                result = {key: arrays[key] if preserve_dtype else arrays[key].astype(np.float64)
                          for key in selected}
        if any(not np.isfinite(a).all() for a in result.values()):
            raise ValueError('Nonfinite numeric data')
        return result
    except (OSError, ValueError, TypeError, KeyError, EOFError, OverflowError,
            zipfile.BadZipFile, zipfile.LargeZipFile, zlib.error, lzma.LZMAError) as exc:
        raise InvalidOutput(f'{path.name}: {type(exc).__name__}: {exc}') from exc


def reference_checked(task, case, path, reader):
    """Wrap only trusted-input validation; programming/scorer errors still escape."""
    try:
        return reader(path)
    except (OSError, ValueError, TypeError, KeyError, EOFError, AssertionError,
            FloatingPointError, zipfile.BadZipFile) as exc:
        raise ReferenceError(f'{task} reference failure: case={case}, file={path}, '
                             f'{type(exc).__name__}: {exc}') from exc


def case_coverage(expected, requested=None, groups=None):
    expected = list(expected)
    requested = list(expected if requested is None else requested)
    if not expected or len(set(expected)) != len(expected):
        raise ValueError('Trusted case inventory must be nonempty and unique')
    if (not requested or len(set(requested)) != len(requested) or
            not set(requested) <= set(expected)):
        raise ValueError('Requested cases must be nonempty, known and unique')
    missing = [c for c in expected if c not in requested]
    result = dict(expected_cases=expected, requested_cases=requested,
                  missing_cases=missing, complete_corpus=not missing,
                  scope='complete_corpus' if not missing else 'subset_diagnostic')
    if groups is not None:
        if set(groups) != set(expected):
            raise ValueError('Group mapping must cover the trusted inventory')
        result['group_coverage'] = {g: dict(expected=sum(groups[c] == g for c in expected),
            evaluated=sum(groups[c] == g for c in requested)) for g in sorted(set(groups.values()))}
    return result
