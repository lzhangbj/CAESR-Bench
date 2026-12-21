"""Strip step r3 (trusted offline Pod, stock runtime): zero the interaction (contact) parameters.

Input: model_stripped_r2.mjb (r1 + r2 strips already applied).
Zeroes what only contact code reads (collision, compiled out of the library) for ALL geoms:
  geom_friction, geom_solref, geom_solimp, geom_solmix, geom_margin, geom_gap, geom_priority -> 0;
  geom_condim -> 3 (the loader requires condim in [0,6]);
  opt.cone -> 0, opt.impratio -> 1, opt.o_margin/o_solref/o_solimp/o_friction -> 0 (contact-only options).
Kept: geom_contype/conaffinity, geom_type/size/pos/quat/bodyid/sameframe, joint/dof constraint data.
Checks that the stock engine gives byte-identical outputs on r2 and r3 for every P1 call (contact disabled,
as in the library)."""
import hashlib
import json
import sys
import time
from pathlib import Path

import numpy as np
import mujoco

import d54cases as C

CFG = json.loads(sys.argv[1])
OUT = Path(CFG['out']); OUT.mkdir(parents=True, exist_ok=True)
RES = {}


def note(k, v):
    RES[k] = v
    (OUT / 'strip_r3.json').write_text(json.dumps(RES, indent=1, sort_keys=True, default=str))


class Stock:
    """kernel.py ComponentKernel semantics on a model without names (hitch site ids 1 and 2)."""
    def __init__(self, m):
        self.m = m
        self.m.opt.disableflags |= int(mujoco.mjtDisableBit.mjDSBL_CONTACT)
        self.d = mujoco.MjData(m)

    def _state(self, s):
        m, d = self.m, self.d
        arr = {}
        for k, n in (('qpos', m.nq), ('qvel', m.nv), ('qacc_warmstart', m.nv)):
            a = np.asarray(s[k], dtype=float)
            if a.shape != (n,) or not np.isfinite(a).all():
                raise ValueError('invalid')
            arr[k] = a
        if abs(np.linalg.norm(arr['qpos'][3:7]) - 1) > 1e-6 or abs(np.linalg.norm(arr['qpos'][22:26]) - 1) > 1e-6:
            raise ValueError('quat')
        t = float(s['time_s'])
        if not np.isfinite(t):
            raise ValueError('time')
        mujoco.mj_resetData(m, d)
        for k, a in arr.items():
            getattr(d, k)[:] = a
        d.time = t

    def _vec(self, x, n):
        a = np.asarray(x, dtype=float)
        if a.shape != (n,) or not np.isfinite(a).all():
            raise ValueError('vec')
        return a

    def geometry(self, s):
        self._state(s); m, d = self.m, self.d
        mujoco.mj_kinematics(m, d); mujoco.mj_comPos(m, d)
        return dict(body_positions=d.xpos.tolist(), body_rotations=d.xmat.reshape(-1, 3, 3).tolist(),
                    geom_positions=d.geom_xpos.tolist(), geom_rotations=d.geom_xmat.reshape(-1, 3, 3).tolist(),
                    hitches={'dog_hitch': d.site_xpos[1].tolist(), 'cart_hitch': d.site_xpos[2].tolist()})

    def point_jacobian(self, s, b, p):
        self._state(s); m, d = self.m, self.d
        if not isinstance(b, int) or not 0 <= b < m.nbody:
            raise ValueError('body')
        p = self._vec(p, 3); mujoco.mj_kinematics(m, d); mujoco.mj_comPos(m, d)
        jp = np.zeros((3, m.nv)); jr = jp.copy(); mujoco.mj_jac(m, d, jp, jr, p, b)
        return dict(translation=jp.tolist(), rotation=jr.tolist())

    def smooth_dynamics(self, s, u):
        self._state(s); m, d = self.m, self.d
        d.ctrl[:] = self._vec(u, m.nu); mujoco.mj_forward(m, d)
        mass = np.zeros((m.nv, m.nv)); mujoco.mj_fullM(m, mass, d.qM)
        return dict(mass=mass.tolist(), bias=d.qfrc_bias.tolist(), smooth_passive=d.qfrc_passive.tolist(),
                    actuator=d.qfrc_actuator.tolist())

    def step(self, s, u, f, dt):
        self._state(s); m, d = self.m, self.d
        dt = float(dt)
        if not np.isfinite(dt) or not 1e-5 <= dt <= .01:
            raise ValueError('dt')
        m.opt.timestep = dt; d.ctrl[:] = self._vec(u, m.nu)
        if np.any(d.ctrl < m.actuator_ctrlrange[:, 0]) or np.any(d.ctrl > m.actuator_ctrlrange[:, 1]):
            raise ValueError('torque')
        d.qfrc_applied[:] = self._vec(f, m.nv); mujoco.mj_step(m, d)
        if d.ncon or any(w.number for w in d.warning):
            raise ValueError('contact/warning')
        return dict(time_s=float(d.time), qpos=d.qpos.tolist(), qvel=d.qvel.tolist(), qacc_warmstart=d.qacc_warmstart.tolist())


def run(obj, op, req):
    try:
        return 'ok', C.flat_outputs(op, C.call(obj, op, req))
    except (ValueError, KeyError, TypeError, OverflowError):
        return 'error', None


def main():
    t0 = time.monotonic()
    r2 = Path(CFG['r2_mjb'])
    m = mujoco.MjModel.from_binary_path(str(r2))
    note('geoms', {'ngeom': int(m.ngeom), 'npair': int(m.npair), 'nexclude': int(m.nexclude)})
    z = {}

    def zero(name, arr, value=0):
        a = np.asarray(arr)
        z[name] = {'bytes': int(a.nbytes), 'differs_before': int(np.count_nonzero(a != value))}
        arr[...] = value
    zero('geom_friction', m.geom_friction)
    zero('geom_solref', m.geom_solref)
    zero('geom_solimp', m.geom_solimp)
    zero('geom_solmix', m.geom_solmix)
    zero('geom_margin', m.geom_margin)
    zero('geom_gap', m.geom_gap)
    zero('geom_priority', m.geom_priority)
    zero('geom_condim (-> 3)', m.geom_condim, value=3)
    opt = {}
    for k, v in (('cone', 0), ('impratio', 1.0)):
        opt[k] = {'differs_before': bool(getattr(m.opt, k) != v)}
        setattr(m.opt, k, v)
    for k in ('o_margin', 'o_solref', 'o_solimp', 'o_friction'):
        a = np.asarray(getattr(m.opt, k))
        opt[k] = {'differs_before': bool(np.any(a != 0))}
        if a.shape:
            getattr(m.opt, k)[...] = 0
        else:
            setattr(m.opt, k, 0.0)
    note('opt', opt)
    out = OUT / 'model_stripped_r3.mjb'
    mujoco.mj_saveModel(m, str(out), None)
    raw = out.read_bytes()
    note('zeroed', z)
    note('stripped_r3', {'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw),
                         'r2_sha256': hashlib.sha256(r2.read_bytes()).hexdigest()})
    data = Path(CFG['data'])
    calls, statuses, outputs, groups, meta = C.load(data / 'log.npz', data / 'invalid.json')
    a = Stock(mujoco.MjModel.from_binary_path(str(r2)))
    b = Stock(mujoco.MjModel.from_binary_path(str(out)))
    n = diff = st = ref_diff = 0
    for (op, req, _), s0, want in zip(calls, statuses, outputs):
        s1, o1 = run(a, op, req)
        s2, o2 = run(b, op, req)
        n += 1
        st += int(s1 != s2) + int(s1 != ('ok' if s0 == 'ok' else 'error'))
        if s1 == 'ok' and s2 == 'ok':
            diff += int(C.compare(op, o2, o1) is not None)
            if want is not None:
                ref_diff += int(C.compare(op, o1, want) is not None)
    note('sanity_stock_r2_vs_r3', {'calls': n, 'outputs_differ_r2_r3': diff, 'outputs_differ_r2_vs_reference': ref_diff,
                                   'status_mismatch': st})
    note('seconds', time.monotonic() - t0)
    note('done', True)


if __name__ == '__main__':
    main()
