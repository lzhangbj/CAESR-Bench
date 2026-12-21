"""Versioned data-only public query and prediction contracts."""
import json
from pathlib import Path
import numpy as np

SPEC = dict(mount_rms_mm=5., mount_p95_mm=10., pressure_rms_kPa=5., pressure_p95_kPa=10.,
            case_success='all four metrics pass separately on active and sealed phases',
            corpus_success_fraction=.8, minimum_per_family_fraction=.5, output_hz=25)
FIELDS = {'times': (151,), 'position_m': (151, 3), 'quaternion_xyzw': (151, 4),
          'reservoir_pressure_Pa': (151, 3)}


def read_json(path):
    return json.loads(Path(path).read_text())


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + '\n')


def validate_query(q):
    if set(q) != {'times', 'duration_s', 'pulses'} or q['duration_s'] != 6:
        raise ValueError('Invalid query fields or duration')
    times = np.asarray(q['times'], dtype=float)
    if times.shape != (151,) or not np.isfinite(times).all() or not np.allclose(times, np.arange(151)/25, rtol=0, atol=1e-10):
        raise ValueError('Query times must be 0..6 seconds at 25 Hz')
    if not isinstance(q['pulses'], list) or not 0 < len(q['pulses']) <= 256:
        raise ValueError('Invalid pulse count')
    for p in q['pulses']:
        if set(p) != {'channel', 'start_s', 'width_s', 'amplitude'}:
            raise ValueError('Invalid pulse fields')
        if type(p['channel']) is not int or not 0 <= p['channel'] < 6:
            raise ValueError('Invalid channel')
        a, w, s = (p[k] for k in ('amplitude', 'width_s', 'start_s'))
        if not all(type(x) in (int, float) and np.isfinite(x) for x in (a, w, s)):
            raise ValueError('Invalid pulse number')
        if not (abs(a) <= .30 and .30 <= w <= .90 and 0 <= s < s+w <= 6):
            raise ValueError('Pulse outside declared domain')
    return times


def controls(pulses, times):
    u = np.zeros((len(times), 6))
    for p in pulses:
        x = (np.asarray(times)-p['start_s'])/p['width_s']
        u[:, p['channel']] += np.where((x > 0) & (x < 1), p['amplitude']*np.sin(np.pi*x)**2, 0.)
    return u


def load_prediction(path):
    """Bounded, numeric-only ZIP/NPY input; never deserialize pickle."""
    import zipfile
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 2*1024**2:
        raise ValueError('Missing, linked or oversized prediction')
    with zipfile.ZipFile(path) as z:
        entries = z.infolist()
        names = [e.filename for e in entries]
        required = {k+'.npy' for k in FIELDS}
        if len(names) != len(set(names)) or not required <= set(names) <= required | {'stroke_m.npy'}:
            raise ValueError('Unexpected archive members')
        if sum(e.file_size for e in entries) > 2*1024**2:
            raise ValueError('Oversized expanded prediction')
        # Reject forged NPY shape headers before NumPy can allocate large arrays.
        for entry in entries:
            with z.open(entry) as f:
                version = np.lib.format.read_magic(f)
                if version == (1, 0):
                    shape, order, dtype = np.lib.format.read_array_header_1_0(f)
                elif version == (2, 0):
                    shape, order, dtype = np.lib.format.read_array_header_2_0(f)
                else:
                    raise ValueError('Unsupported NPY version')
                expected = FIELDS.get(entry.filename[:-4], (151, 6))
                if shape != expected or dtype.kind not in 'fiu' or dtype.hasobject:
                    raise ValueError('Invalid NPY header')
                if int(np.prod(shape))*dtype.itemsize > 2*1024**2:
                    raise ValueError('Oversized numeric payload')
    with np.load(path, allow_pickle=False) as z:
        result = {k: z[k] for k in FIELDS}
    for k, shape in FIELDS.items():
        a = result[k]
        if a.shape != shape or a.dtype.kind not in 'fiu' or not np.isfinite(a).all():
            raise ValueError('Invalid array: '+k)
    return result
