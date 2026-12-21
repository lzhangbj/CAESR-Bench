"""Public structural validation only; no reference, geometry gate or contact law."""
import numpy as np


def validate_observables(data, times, nodes, tolerance=1e-10):
    shapes = {'time': times.shape, 'x': (len(times), nodes, 2),
              'angle': (len(times), 3), 'idler': (len(times), 2)}
    for key, shape in shapes.items():
        if key not in data:
            raise ValueError(f'missing {key}')
        value = np.asarray(data[key])
        if value.shape != shape or value.dtype.kind not in 'fiu' or not np.isfinite(value).all():
            raise ValueError(f'invalid {key}: shape, dtype or finite values')
        # abs(int64_min) overflows; comparisons preserve the safety bound.
        if np.any(value > 1e6) or np.any(value < -1e6):
            raise ValueError(f'{key} exceeds numeric safety bound')
    if not np.allclose(data['time'], times, rtol=0, atol=tolerance):
        raise ValueError('timestamps must match; resampling and missing frames are not accepted')
