"""Exact numeric mesh identity for per-call measurement caches."""
import hashlib
import numpy as np


def _mesh_fingerprint(mesh):
    """Exact per-call memoization identity, including dtype, shape and ordering."""
    digest=hashlib.sha256()
    for name in ('vertices','triangles'):
        value=np.ascontiguousarray(mesh[name])
        digest.update(str((name,value.dtype.str,value.shape)).encode())
        digest.update(memoryview(value).cast('B'))
    return digest.digest()
