"""In-process D5.4 component support (pure Python ctypes wrapper; standard library plus NumPy).

Drop-in replacement for ``sdk.SupportClient``: the same four methods with the same argument
and return shapes (plain lists, as the client decodes them from JSON). Before anything else each call
serializes its request exactly as the client does, so requests the client refuses locally raise the
same exception with the same text (e.g. ValueError('Out of range float values are not JSON
compliant: nan')). Input checks then reproduce ``kernel.py`` exactly (same order, same NumPy
conversions); every request the service would refuse raises exactly ``ValueError('invalid support
request')``, as the client does, with the kernel's own reason in ``.detail``. The library holds one component instance: calls are not reentrant (a concurrent call
fails with reason 'busy').

Start-up self-test: the first time a library file is loaded in a process, ~40 calls on public demo
states are replayed and their outputs compared (sha256 of the float64 bytes) with selftest.json;
any difference raises RuntimeError("D5.4 component self-test failed: ...").
Command line: python3 d54support.py --selftest [--library PATH] [--selftest-file PATH]
prints one JSON line and exits 0 (pass) or 1 (fail)."""
import ctypes
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

_DEFAULT = Path(__file__).resolve().with_name('libd54support.so')
_SELFTEST = Path(__file__).resolve().with_name('selftest.json')
_OUT_FIELDS = {'geometry': ('body_positions', 'body_rotations', 'geom_positions', 'geom_rotations',
                            'dog_hitch', 'cart_hitch'),
               'point_jacobian': ('translation', 'rotation'),
               'smooth_dynamics': ('mass', 'bias', 'smooth_passive', 'actuator'),
               'step': ('time_s', 'qpos', 'qvel', 'qacc_warmstart')}
_TESTED = {}   # resolved library path -> self-test record
_REASONS = {1: 'busy', 2: 'embedded model failed to load', 3: 'invalid state', 4: 'invalid time',
            5: 'invalid timestep', 6: 'invalid vector', 7: 'torque outside limits',
            8: 'invalid body', 9: 'unsupported state', 10: 'component dynamics warning',
            11: 'component error'}


def SupportError(detail):
    """The error a SupportClient caller sees for a request the service refuses: exactly
    ValueError('invalid support request'); the kernel's own reason is attached as .detail."""
    exc = ValueError('invalid support request')
    exc.detail = detail
    return exc


_MAX_REQUEST = 1024 * 1024


def _client_default(x):
    # sdk.py SupportClient._call's json default, verbatim in behaviour
    if isinstance(x, np.ndarray):
        return x.tolist()
    if isinstance(x, np.generic):
        return x.item()
    raise TypeError('not JSON serializable')


def _wire(op, **kw):
    """Serialize exactly as SupportClient does before sending, so that requests the client itself
    refuses (NaN/inf -> ValueError 'Out of range float values are not JSON compliant: nan',
    unserializable objects -> TypeError) fail here with the same exception and text."""
    raw = json.dumps(dict(op=op, **kw), allow_nan=False, default=_client_default).encode() + b'\n'
    if len(raw) > _MAX_REQUEST:            # the service drops the connection without a reply
        raise RuntimeError('support disconnected')


_D = ctypes.POINTER(ctypes.c_double)


def _ptr(a):
    return None if a is None else a.ctypes.data_as(_D)


def _dec(x):
    if isinstance(x, str):
        return float.fromhex(x)
    if isinstance(x, dict):
        return {k: _dec(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_dec(v) for v in x]
    return x


def _digest(op, result):
    if op == 'geometry':
        result = dict(result, dog_hitch=result['hitches']['dog_hitch'], cart_hitch=result['hitches']['cart_hitch'])
    return hashlib.sha256(b''.join(np.ascontiguousarray(result[f], dtype=np.float64).tobytes()
                                   for f in _OUT_FIELDS[op])).hexdigest()


def run_selftest(lib, selftest_file=None):
    """-> record dict; record['ok'] is False on any mismatch or error."""
    t0 = time.perf_counter()
    rec = {'ok': False, 'calls': 0, 'failures': []}
    try:
        doc = json.loads(Path(selftest_file or os.environ.get('D54_SUPPORT_SELFTEST') or _SELFTEST).read_text())
        for i, row in enumerate(doc['calls']):
            op, req = row['op'], _dec(row['request'])
            try:
                if op == 'geometry':
                    res = lib.geometry(req['state'])
                elif op == 'point_jacobian':
                    res = lib.point_jacobian(req['state'], req['body_id'], req['point_world'])
                elif op == 'smooth_dynamics':
                    res = lib.smooth_dynamics(req['state'], req['torque'])
                else:
                    res = lib.step(req['state'], req['torque'], req['interaction_force'], req['dt_s'])
                if _digest(op, res) != row['sha256']:
                    rec['failures'].append(f'call {i} ({op}): output differs')
            except ValueError as exc:
                rec['failures'].append(f'call {i} ({op}): {getattr(exc, "detail", exc)}')
            rec['calls'] += 1
        rec['ok'] = rec['calls'] > 0 and not rec['failures']
    except Exception as exc:     # noqa: BLE001 - any problem is a failed self-test
        rec['failures'].append(f'{type(exc).__name__}: {exc}')
    lib.calls = {}
    rec['seconds'] = round(time.perf_counter() - t0, 6)
    return rec


class SupportLibrary:
    def __init__(self, path=None, *, selftest=True):
        path = Path(path or os.environ.get('D54_SUPPORT_LIBRARY') or _DEFAULT)
        lib = ctypes.CDLL(str(path), mode=os.RTLD_LOCAL)
        st = [_D, _D, _D, ctypes.c_double]
        lib.d54_info.argtypes = [ctypes.POINTER(ctypes.c_int), ctypes.c_int]
        lib.d54_geometry.argtypes = st + [_D] * 5
        lib.d54_point_jacobian.argtypes = st + [ctypes.c_int, _D, _D, _D]
        lib.d54_smooth_dynamics.argtypes = st + [_D] * 5
        lib.d54_step.argtypes = st + [_D, _D, ctypes.c_double, _D, _D, _D, _D]
        for f in (lib.d54_info, lib.d54_geometry, lib.d54_point_jacobian, lib.d54_smooth_dynamics,
                  lib.d54_step):
            f.restype = ctypes.c_int
        self._lib = lib
        dims = (ctypes.c_int * 6)()
        self._check(lib.d54_info(dims, 6))
        self.nq, self.nv, self.nu, self.nbody, self.ngeom = dims[:5]
        self.calls = {}
        self.path = path.resolve()
        if selftest and str(self.path) not in _TESTED:
            rec = run_selftest(self)
            _TESTED[str(self.path)] = rec
            if not rec['ok']:
                raise RuntimeError('D5.4 component self-test failed: ' + '; '.join(rec['failures'][:5])
                                   + f' ({len(rec["failures"])} failures, library {self.path})')

    def close(self):
        pass

    def _check(self, rc):
        if rc:
            raise SupportError(_REASONS.get(rc, f'error {rc}'))

    # kernel.py ComponentKernel._state, without the component part
    def _state(self, state):
        try:
            arrays = {}
            for key, n in (('qpos', self.nq), ('qvel', self.nv), ('qacc_warmstart', self.nv)):
                a = np.asarray(state[key], dtype=float)
                if a.shape != (n,) or not np.isfinite(a).all():
                    raise ValueError(f'invalid {key}')
                arrays[key] = np.ascontiguousarray(a, dtype=np.float64)
            if (abs(np.linalg.norm(arrays['qpos'][3:7]) - 1) > 1e-6
                    or abs(np.linalg.norm(arrays['qpos'][22:26]) - 1) > 1e-6):
                raise ValueError('free-body quaternions must be normalized')
            time = float(state['time_s'])
            if not np.isfinite(time):
                raise ValueError('invalid time')
        except (ValueError, KeyError, TypeError, OverflowError) as exc:
            raise SupportError(str(exc)) from None
        return arrays['qpos'], arrays['qvel'], arrays['qacc_warmstart'], time

    @staticmethod
    def _vector(value, n):
        """kernel.py _vector; None where the kernel would raise at this point."""
        try:
            a = np.asarray(value, dtype=float)
        except (ValueError, TypeError, OverflowError):
            return None
        if a.shape != (n,) or not np.isfinite(a).all():
            return None
        return np.ascontiguousarray(a, dtype=np.float64)

    def _count(self, op):
        self.calls[op] = self.calls.get(op, 0) + 1

    def geometry(self, state):
        self._count('geometry')
        _wire('geometry', state=state)
        q, v, w, t = self._state(state)
        bp = np.empty((self.nbody, 3)); br = np.empty((self.nbody, 3, 3))
        gp = np.empty((self.ngeom, 3)); gr = np.empty((self.ngeom, 3, 3)); h = np.empty((2, 3))
        self._check(self._lib.d54_geometry(_ptr(q), _ptr(v), _ptr(w), t, _ptr(bp), _ptr(br),
                                           _ptr(gp), _ptr(gr), _ptr(h)))
        return dict(body_positions=bp.tolist(), body_rotations=br.tolist(),
                    geom_positions=gp.tolist(), geom_rotations=gr.tolist(),
                    hitches={'dog_hitch': h[0].tolist(), 'cart_hitch': h[1].tolist()})

    def point_jacobian(self, state, body_id, point_world):
        self._count('point_jacobian')
        _wire('point_jacobian', state=state, body_id=body_id, point_world=point_world)
        q, v, w, t = self._state(state)
        if isinstance(body_id, np.integer):   # the client sends NumPy integers as plain ints
            body_id = body_id.item()
        if not isinstance(body_id, int) or not 0 <= body_id < self.nbody:
            raise SupportError('invalid body')
        p = self._vector(point_world, 3)
        if p is None:
            raise SupportError('invalid vector')
        jp = np.empty((3, self.nv)); jr = np.empty((3, self.nv))
        self._check(self._lib.d54_point_jacobian(_ptr(q), _ptr(v), _ptr(w), t, int(body_id),
                                                 _ptr(p), _ptr(jp), _ptr(jr)))
        return dict(translation=jp.tolist(), rotation=jr.tolist())

    def smooth_dynamics(self, state, torque):
        self._count('smooth_dynamics')
        _wire('smooth_dynamics', state=state, torque=torque)
        q, v, w, t = self._state(state)
        u = self._vector(torque, self.nu)
        if u is None:
            raise SupportError('invalid vector')
        mass = np.empty((self.nv, self.nv)); bias = np.empty(self.nv)
        passive = np.empty(self.nv); act = np.empty(self.nv)
        self._check(self._lib.d54_smooth_dynamics(_ptr(q), _ptr(v), _ptr(w), t, _ptr(u),
                                                  _ptr(mass), _ptr(bias), _ptr(passive), _ptr(act)))
        return dict(mass=mass.tolist(), bias=bias.tolist(), smooth_passive=passive.tolist(),
                    actuator=act.tolist())

    def step(self, state, torque, interaction_force, dt_s):
        self._count('step')
        _wire('step', state=state, torque=torque, interaction_force=interaction_force, dt_s=dt_s)
        q, v, w, t = self._state(state)
        try:
            dt = float(dt_s)
        except (ValueError, TypeError, OverflowError) as exc:
            raise SupportError(str(exc)) from None
        # the library checks dt and sets the timestep before looking at the vectors, as the
        # kernel does; an unconvertible vector is passed as NULL and fails at the same point
        u = self._vector(torque, self.nu)
        f = self._vector(interaction_force, self.nv)
        tout = ctypes.c_double()
        qo = np.empty(self.nq); vo = np.empty(self.nv); wo = np.empty(self.nv)
        self._check(self._lib.d54_step(_ptr(q), _ptr(v), _ptr(w), t, _ptr(u), _ptr(f), dt,
                                       ctypes.byref(tout), _ptr(qo), _ptr(vo), _ptr(wo)))
        return dict(time_s=float(tout.value), qpos=qo.tolist(), qvel=vo.tolist(),
                    qacc_warmstart=wo.tolist())


def _main(argv):
    import argparse
    ap = argparse.ArgumentParser(description='D5.4 component library self-test')
    ap.add_argument('--selftest', action='store_true', required=True)
    ap.add_argument('--library')
    ap.add_argument('--selftest-file')
    a = ap.parse_args(argv)
    out = {'ok': False}
    try:
        lib = SupportLibrary(a.library, selftest=False)
        out['library'] = str(lib.path)
        out['library_sha256'] = hashlib.sha256(lib.path.read_bytes()).hexdigest()
        out.update(run_selftest(lib, a.selftest_file))
    except Exception as exc:     # noqa: BLE001
        out['failures'] = [f'{type(exc).__name__}: {exc}']
    print(json.dumps(out, sort_keys=True))
    return 0 if out['ok'] else 1


if __name__ == '__main__':
    sys.exit(_main(sys.argv[1:]))
