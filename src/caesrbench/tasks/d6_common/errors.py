"""Separate candidate-invalid output from failures of trusted evaluation inputs."""
from pathlib import Path
import json
import numpy as np


class InfrastructureError(RuntimeError):
    """No complete benchmark result may be published for this evaluation."""


class InvalidPrediction(ValueError):
    """Candidate output violates the public contract."""


def real_array(value, *, shape=None, name='array'):
    def has_bool(x):
        if isinstance(x,(bool,np.bool_)):return True
        return isinstance(x,(list,tuple)) and any(has_bool(v) for v in x)
    if has_bool(value):raise ValueError(name+' cannot contain boolean coordinates')
    array = np.asarray(value)
    if array.dtype.kind not in 'fiu' or not np.isfinite(array).all():
        raise ValueError(name + ' must contain finite real numbers')
    if shape is not None and array.shape != shape:
        raise ValueError(name + ' shape mismatch')
    return array


def reference_json(path):
    try:
        return json.loads(Path(path).read_text())
    except Exception as exc:
        raise InfrastructureError('Cannot read trusted JSON: ' + str(path)) from exc


def reference_npz(path):
    try:
        with np.load(path, allow_pickle=False) as data:
            return {key: data[key].copy() for key in data.files}
    except Exception as exc:
        raise InfrastructureError('Cannot read trusted NPZ: ' + str(path)) from exc
