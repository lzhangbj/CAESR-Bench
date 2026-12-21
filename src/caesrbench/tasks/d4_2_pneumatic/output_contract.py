"""Public prediction validation, shared by private judging and development tools."""
import numpy as np
try:
    from .contract import FIELDS, load_prediction, validate_query
except ImportError:
    from pneumatic_contract import FIELDS, load_prediction, validate_query

def validate_arrays(pred, times):
    for k, shape in FIELDS.items():
        a = np.asarray(pred[k])
        if a.shape != shape or a.dtype.kind not in 'fiu' or not np.isfinite(a).all():
            raise ValueError('Invalid '+k)
    if np.max(abs(pred['times']-times)) >= 1e-8:
        raise ValueError('Timestamp mismatch')
    if np.max(abs(np.linalg.norm(pred['quaternion_xyzw'], axis=1)-1)) >= 1e-3:
        raise ValueError('Non-unit quaternion')
    if np.min(pred['reservoir_pressure_Pa']) <= 0:
        raise ValueError('Nonpositive pressure')



def check(path,query):
    validate_arrays(load_prediction(path),validate_query(query))
    return dict(valid=True,correctness_evaluated=False,
                checked=['NPZ schema','clock','finite values','unit quaternions','positive pressure'],
                not_checked=['hidden response accuracy'])
