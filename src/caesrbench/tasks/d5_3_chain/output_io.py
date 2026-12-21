"""Bounded public trajectory loading; untrusted diagnostic fields are never scores."""
import numpy as np
try:
    from caesrbench.tasks.c2_common.evaluation_support import numeric_npz
except ModuleNotFoundError:
    from .evaluation_support import numeric_npz


def load_observables(path):
    fields = dict(time=(385,), x=(385,58,2), angle=(385,3), idler=(385,2))
    optional = dict(v=(385,58,2), omega=(385,3), spin=(385,58),
                    diagnostics=lambda s:len(s)==2 and s[0]==385 and 0<s[1]<=16,
                    stats=lambda s:len(s)==2 and s[0]==385 and 0<s[1]<=16,
                    contacts=(385,58,3), contact_ids=(385,58,3))
    return numeric_npz(path,fields,optional_shapes=optional,preserve_dtype=True)
