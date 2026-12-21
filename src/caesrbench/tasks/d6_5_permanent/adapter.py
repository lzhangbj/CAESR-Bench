"""Pure constitutive trials, environment-owned assembly, commit on accepted solve."""
import copy
import importlib.util
import json
import sys
from pathlib import Path
import numpy as np
from .equilibrium import Equilibrium
from .mesh import THICK

class DomainError(ValueError):
    """A physically inadmissible trial; solver may backtrack."""


def load_material(path):
    path=Path(path).resolve();sys.path.insert(0,str(path.parent))
    spec = importlib.util.spec_from_file_location('submission_material', Path(path))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name]=module
    spec.loader.exec_module(module)
    return module.Material()


def encode_state(state):
    if isinstance(state, np.ndarray):
        if state.dtype.kind not in 'fiu' or not np.isfinite(state).all():
            raise ValueError('State arrays must be finite real numeric arrays')
        return {'__array__': state.tolist(), 'dtype': state.dtype.str, 'shape': list(state.shape)}
    if isinstance(state, dict):
        if not all(isinstance(k, str) and k != '__array__' for k in state):
            raise ValueError('State keys must be strings, excluding reserved __array__')
        return {k: encode_state(v) for k, v in state.items()}
    if isinstance(state, (list, tuple)):
        return [encode_state(v) for v in state]
    if state is None or isinstance(state, (str, bool, int, float)):
        if isinstance(state, (int, float)) and not np.isfinite(state):
            raise ValueError('Nonfinite state')
        return state
    raise ValueError('State must be serializable; no objects or executable payloads')


def decode_state(state):
    if isinstance(state, dict):
        if '__array__' in state:
            if set(state) not in ({'__array__','dtype'}, {'__array__','dtype','shape'}):
                raise ValueError('Invalid encoded array fields')
            dtype = np.dtype(state['dtype'])
            if dtype.kind not in 'fiu':
                raise ValueError('State arrays must be real numeric arrays')
            array = np.asarray(state['__array__'], dtype=dtype)
            if 'shape' in state:
                shape = state['shape']
                if (not isinstance(shape, list) or len(shape)>32 or
                        any(type(n) is not int or n<0 or n>np.iinfo(np.intp).max for n in shape)):
                    raise ValueError('Invalid encoded array shape')
                import math
                if math.prod(shape) != array.size:
                    raise ValueError('Encoded array size mismatch')
                array = array.reshape(shape)
            if not np.isfinite(array).all():
                raise ValueError('Nonfinite encoded array')
            return array
        return {k: decode_state(v) for k, v in state.items()}
    if isinstance(state, list):
        return [decode_state(v) for v in state]
    return state


class Environment(Equilibrium):
    def __init__(self, material):
        super().__init__(17)
        self.material = material
        self.state = material.initial_state({'triangle_count': len(self.tri),
            'rest_material_coordinates': self.X[:, :2].copy(),
            'triangles': self.tri.copy()})
        self._check_state(self.state)

    @staticmethod
    def _check_state(state):
        if len(json.dumps(encode_state(state), allow_nan=False)) > 8 * 1024**2:
            raise ValueError('Material state exceeds 8 MiB')

    def energy(self, x, H=None, relative=False):
        t = self.tri
        Ds = np.stack([x[t[:, 1]]-x[t[:, 0]], x[t[:, 2]]-x[t[:, 0]]], axis=2)
        F = Ds @ self.inv
        try:
            # Plugin never receives a reference to committed state or solver geometry.
            U, P, trial = self.material.evaluate(F.copy(), copy.deepcopy(self.state))
        except DomainError:
            return 1e30, np.zeros_like(x), None
        U, P = np.asarray(U, dtype=float), np.asarray(P, dtype=float)
        if U.shape != (len(t),) or P.shape != F.shape or not np.isfinite(U).all() or not np.isfinite(P).all():
            raise ValueError('Invalid material energy/stress shape or nonfinite response')
        G = (P @ self.inv.transpose(0, 2, 1)) * self.area[:, None, None]
        g = np.zeros_like(x)
        np.add.at(g, t[:, 1], G[:, :, 0]); np.add.at(g, t[:, 2], G[:, :, 1])
        np.add.at(g, t[:, 0], -G.sum(axis=2))
        e1, e2 = x[t[:, 1]]-x[t[:, 0]], x[t[:, 2]]-x[t[:, 0]]
        raw = np.cross(e1, e2); norms = np.linalg.norm(raw, axis=1)
        if np.min(norms) <= 1e-14:
            return 1e30, np.zeros_like(x), None
        nn = raw / norms[:, None]; ia, ib = self.hinges.T
        bend = float(np.sum(self.bw*(1-np.sum(nn[ia]*nn[ib], axis=1))))
        gn = np.zeros_like(nn)
        np.add.at(gn, ia, -self.bw[:, None]*nn[ib]); np.add.at(gn, ib, -self.bw[:, None]*nn[ia])
        gr = (gn-nn*np.sum(nn*gn, axis=1)[:, None])/norms[:, None]
        gb, gc = np.cross(e2, gr), np.cross(gr, e1)
        np.add.at(g, t[:, 1], gb); np.add.at(g, t[:, 2], gc); np.add.at(g, t[:, 0], -gb-gc)
        return float(np.sum(self.area*U))+bend, g, {'state': trial}

    def commit(self, x, info):
        self._check_state(info['state'])
        self.state = copy.deepcopy(info['state'])
        self.x = x.copy()

    def checkpoint(self):
        return dict(schema_version=2, x=self.x.tolist(), state=encode_state(self.state),
            lasttarget=None if self.lasttarget is None else self.lasttarget.tolist(),
            lastforces=self.lastforces.tolist(), bound=self.bound.tolist())

    def restore(self, data):
        # Validate into temporaries, so a malformed checkpoint cannot partially restore.
        if data.get('schema_version',1) not in (1,2):
            raise ValueError('Unknown checkpoint version')
        def coordinates(value):
            result=np.asarray(value)
            if result.dtype.kind not in 'fiu' or result.shape!=self.X.shape or not np.isfinite(result).all():
                raise ValueError('Invalid checkpoint coordinates/forces')
            return result.astype(float,copy=True)
        x=coordinates(data['x']);forces=coordinates(data['lastforces'])
        target=None if data['lasttarget'] is None else coordinates(data['lasttarget'])
        bound=np.asarray(data['bound'])
        if (bound.ndim!=1 or bound.dtype.kind not in 'iu' or len(np.unique(bound))!=len(bound)
                or np.any(bound<0) or np.any(bound>=len(self.X))):
            raise ValueError('Invalid checkpoint boundary')
        state=decode_state(data['state']);self._check_state(state)
        self.x=x;self.state=state;self.lasttarget=target
        self.lastforces=forces;self.bound=bound.astype(int,copy=True)
