"""Strip step r2 (trusted offline Pod, stock runtime): zero visual-only geom/site/light data.

Input: model_stripped.mjb (r1: meshes, textures, materials, names, paths already zeroed).
Zeroes what is neither an output of the four operations nor published in model.json:
  all geoms:          geom_rgba, geom_matid (-> -1)
  visual-only geoms:  geom_size, geom_rbound, geom_aabb   (ids not in model.json collision_geometry)
  all BVH nodes:      bvh_aabb
  sites:              site_size, site_rgba, site_matid (-> -1)
  lights:             light_ambient, light_diffuse, light_specular
Kept: geom_pos/geom_quat/body/type of every geom (geometry() returns world poses of ALL geoms).
Checks that the stock engine gives byte-identical outputs on r1 and r2 for every P1 call (site ids
fixed, since names are zeroed). Writes probe_r2.npz with the ORIGINAL values for the search."""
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
    (OUT / 'strip_r2.json').write_text(json.dumps(RES, indent=1, sort_keys=True, default=str))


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
    pub = json.loads((Path(CFG['public']) / 'model.json').read_text())
    coll = sorted(g['id'] for g in pub['collision_geometry'])
    r1 = Path(CFG['r1_mjb'])
    m = mujoco.MjModel.from_binary_path(str(r1))
    orig = mujoco.MjModel.from_xml_path(CFG['model'])
    visual = [i for i in range(m.ngeom) if i not in set(coll)]
    note('geoms', {'ngeom': int(m.ngeom), 'collision_public': len(coll), 'visual_only': len(visual),
                   'visual_collidable': int(sum(1 for i in visual if m.geom_contype[i] or m.geom_conaffinity[i]))})
    # probes: ORIGINAL values of everything zeroed here
    probe = {'geom_size_visual_f64': np.array([orig.geom_size[i] for i in visual]),
             'geom_rgba_f32': np.asarray(orig.geom_rgba, np.float32),
             'site_size_f64': np.asarray(orig.site_size), 'site_rgba_f32': np.asarray(orig.site_rgba, np.float32),
             'light_colors_f32': np.concatenate([np.asarray(orig.light_ambient, np.float32), np.asarray(orig.light_diffuse, np.float32),
                                                 np.asarray(orig.light_specular, np.float32)], axis=1),
             'geom_rbound_visual_f64': np.array([[orig.geom_rbound[i]] for i in visual]),
             'geom_aabb_visual_f64': np.array([orig.geom_aabb[i] for i in visual])}
    np.savez(OUT / 'probe_r2.npz', **probe)
    z = {}

    def zero(name, arr, idx=None, value=0):
        a = arr if idx is None else arr[idx]
        z[name] = {'bytes': int(a.nbytes), 'nonzero_before': int(np.count_nonzero(a if value == 0 else a != value))}
        if idx is None:
            arr[...] = value
        else:
            arr[idx] = value
    zero('geom_rgba (all geoms)', m.geom_rgba)
    zero('geom_matid (all geoms, -> -1)', m.geom_matid, value=-1)
    zero('geom_size (visual-only geoms)', m.geom_size, visual)
    zero('geom_rbound (visual-only geoms)', m.geom_rbound, visual)
    zero('geom_aabb (visual-only geoms)', m.geom_aabb, visual)
    zero('bvh_aabb (all nodes)', m.bvh_aabb)
    zero('site_size', m.site_size)
    zero('site_rgba', m.site_rgba)
    zero('site_matid (-> -1)', m.site_matid, value=-1)
    zero('light_ambient', m.light_ambient)
    zero('light_diffuse', m.light_diffuse)
    zero('light_specular', m.light_specular)
    out = OUT / 'model_stripped_r2.mjb'
    mujoco.mj_saveModel(m, str(out), None)
    raw = out.read_bytes()
    note('zeroed', z)
    note('zeroed_total_bytes', int(sum(v['bytes'] for v in z.values())))
    note('stripped_r2', {'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw),
                         'r1_sha256': hashlib.sha256(r1.read_bytes()).hexdigest()})
    # sanity: stock engine on r1 vs r2, all P1 calls, byte comparison of every output
    data = Path(CFG['data'])
    calls, statuses, outputs, groups, meta = C.load(data / 'log.npz', data / 'invalid.json')
    a = Stock(mujoco.MjModel.from_binary_path(str(r1)))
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
    note('sanity_stock_r1_vs_r2', {'calls': n, 'outputs_differ_r1_r2': diff, 'outputs_differ_r1_vs_reference': ref_diff,
                                   'status_mismatch': st})
    note('seconds', time.monotonic() - t0)
    note('done', True)


if __name__ == '__main__':
    main()
