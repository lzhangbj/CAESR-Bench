"""Public state contract and frame math. No physical stepping is implemented here."""
import json
import math
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation

TIMESTAMP_TOLERANCE_S = 1e-6


def matches_time(value, expected):
    """Absolute, inclusive protocol timestamp tolerance; independent of state dtype."""
    try:
        return type(value) in (int, float) and math.isfinite(value) and abs(value-expected) <= TIMESTAMP_TOLERANCE_S
    except (TypeError, ValueError, OverflowError):
        return False


FIELDS = {'object_id', 'position_m', 'quaternion_xyzw',
          'linear_velocity_m_s', 'angular_velocity_rad_s'}


def read_json(path):
    return json.loads(Path(path).read_text(), parse_constant=lambda s: (_ for _ in ()).throw(ValueError(s)))


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + '\n')


def vector(value, size):
    if not isinstance(value, list) or len(value) != size or any(type(x) not in (float, int) for x in value):
        raise ValueError(f'Expected {size} finite numbers')
    try:
        out = np.asarray(value, dtype=float)
    except (OverflowError, TypeError, ValueError) as exc:
        raise ValueError('Unrepresentable state number') from exc
    if not np.isfinite(out).all() or np.max(np.abs(out)) > 1e6:
        raise ValueError('Nonfinite or out-of-contract state')
    return out


def validate_body(body, expected_id=None):
    if not isinstance(body, dict) or set(body) != FIELDS:
        raise ValueError('Incorrect object state fields')
    if not isinstance(body['object_id'], str) or (expected_id is not None and body['object_id'] != expected_id):
        raise ValueError('Incorrect object ID')
    for key in FIELDS - {'object_id', 'quaternion_xyzw'}:
        vector(body[key], 3)
    q = vector(body['quaternion_xyzw'], 4)
    if abs(np.linalg.norm(q) - 1) > 1e-5:
        raise ValueError('Quaternion must be normalized')
    return body


def validate_state(state, ids, expected_time=None):
    if not isinstance(state, dict) or set(state) != {'time_s', 'bodies'}:
        raise ValueError('Expected time_s and bodies')
    time = vector([state['time_s']], 1)[0]
    if time < 0 or (expected_time is not None and not matches_time(state['time_s'], expected_time)):
        raise ValueError('Incorrect physical time')
    if not isinstance(state['bodies'], list) or len(state['bodies']) != len(ids):
        raise ValueError('Incorrect body count')
    by_id = {b.get('object_id'): b for b in state['bodies'] if isinstance(b, dict)}
    if set(by_id) != set(ids) or len(by_id) != len(state['bodies']):
        raise ValueError('Incorrect/duplicate body IDs')
    for name in ids:
        validate_body(by_id[name], name)
    return state


def rotation(q):
    return Rotation.from_quat(q).as_matrix()


def poses(state):
    return {b['object_id']: {'position_m': b['position_m'], 'quaternion_xyzw': b['quaternion_xyzw']}
            for b in state['bodies']}


def validate_times(times, dt):
    if not isinstance(times, list) or not times:
        raise ValueError('Output times must be a nonempty list')
    previous = 0
    for t in times:
        vector([t], 1)
        if t <= previous or t > 6 or abs(t / dt - round(t / dt)) > 1e-7:
            raise ValueError('Times must increase, be <=6 s and lie on the fixed tick grid')
        previous = t
