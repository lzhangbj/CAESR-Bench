"""Current base containment and a continuous, substep-sampled equipment hold."""
import mujoco
import numpy as np

# Conservative floating-point equality band, not permission to cross a line.
BOUNDARY_EPS = 1e-9
BASE_GEOMS = {ident: (ident + '/device_box',) for ident in ('T1', 'T2', 'T3')}
BASE_DIMENSIONS = {'T1': [.6, .6], 'T2': [.5, 2.4], 'T3': [1.2, 1.4]}


def contained(lo, hi, bounds):
    x0, y0, x1, y1 = bounds
    return bool(lo[0] > x0 + BOUNDARY_EPS and hi[0] < x1 - BOUNDARY_EPS
                and lo[1] > y0 + BOUNDARY_EPS and hi[1] < y1 - BOUNDARY_EPS)


class Judge:
    def __init__(self, model, layout, dt=.05):
        self.m, self.layout, self.dt = model, layout, dt
        self.quiet_seconds = 0.
        self.predicates = {}
        self._since = None
        self._last_time = None
        self._scratch = mujoco.MjData(model)
        self._geometry_groups = {k: [model.geom(n).id for n in names] for k, names in BASE_GEOMS.items()}
        self._target_vel = {k: [model.joint(k+'/'+n).dofadr[0] for n in ('cart_x','cart_y','cart_yaw')] for k in BASE_GEOMS}
        self._target_geom = np.array([model.geom(i).name.startswith(('T1/', 'T2/', 'T3/')) for i in range(model.ngeom)])
        self._robot_geom = np.array([model.geom(i).name.startswith(('r0/', 'r1/')) for i in range(model.ngeom)])

    def geoms(self, prefix):
        return self._geometry_groups[prefix.rstrip('/')]

    def bounds(self, data, geoms):
        lows, highs = [], []
        for g in geoms:
            kind = int(self.m.geom_type[g]); s = self.m.geom_size[g]
            R = data.geom_xmat[g].reshape(3, 3); c = data.geom_xpos[g]
            if kind == 7:
                mesh = int(self.m.geom_dataid[g]); start = self.m.mesh_vertadr[mesh]
                points = self.m.mesh_vert[start:start+self.m.mesh_vertnum[mesh]] @ R.T + c
                lows.append(points.min(0)); highs.append(points.max(0)); continue
            if kind == 3: ext = s[0] + s[1]*abs(R[:, 2])
            elif kind == 5: ext = s[0]*np.sqrt(np.maximum(0., 1.-R[:, 2]**2)) + s[1]*abs(R[:, 2])
            elif kind == 2: ext = np.full(3, s[0])
            elif kind == 4: ext = np.sqrt((R**2) @ (s**2))
            elif kind == 6: ext = abs(R) @ s
            else: raise ValueError('Unsupported containment geometry')
            lows.append(c-ext); highs.append(c+ext)
        return np.min(lows, axis=0), np.max(highs, axis=0)

    def update(self, data):
        # mj_step leaves geometry at the start of integration. Forward a private
        # copy: geometry, velocity and solved contacts now refer to one instant,
        # without modifying the real integrator warmstart or control state.
        d = self._scratch
        for name in ('qpos','qvel','act','ctrl','qacc_warmstart','qfrc_applied','xfrc_applied','mocap_pos','mocap_quat','eq_active'):
            getattr(d,name)[:]=getattr(data,name)
        d.time=data.time
        warnings=d.warning.number.copy()
        mujoco.mj_forward(self.m, d)
        if not all(np.isfinite(getattr(d,n)).all() for n in ('qpos','qvel','qacc')):
            raise RuntimeError('Nonfinite judge state')
        for warning in (mujoco.mjtWarning.mjWARN_BADQPOS,mujoco.mjtWarning.mjWARN_BADQVEL,mujoco.mjtWarning.mjWARN_BADQACC,mujoco.mjtWarning.mjWARN_BADCTRL):
            if d.warning.number[int(warning)]>warnings[int(warning)]:raise RuntimeError('Numerical warning while evaluating current state')
        p = {}; quiet = True
        for ident, x, y, w, h in self.layout['goals']:
            lo, hi = self.bounds(d, self._geometry_groups[ident])
            p[ident] = contained(lo, hi, (x-w/2, y-h/2, x+w/2, y+h/2))
            v = d.qvel[self._target_vel[ident]]
            quiet &= np.linalg.norm(v[:2]) < .02 and abs(v[2]) < .03
        released = True
        for k, c in enumerate(d.contact):
            if ((self._target_geom[c.geom1] and self._robot_geom[c.geom2]) or
                (self._target_geom[c.geom2] and self._robot_geom[c.geom1])):
                force = np.zeros(6); mujoco.mj_contactForce(self.m, d, k, force)
                if np.linalg.norm(force[:3]) > 1.: released = False
        now = float(data.time)
        if self._last_time is not None and now < self._last_time - 1e-12:
            raise RuntimeError('Judge clock moved backwards')
        if all(p.values()) and quiet and released:
            if self._since is None: self._since = now
            self.quiet_seconds = max(0., now-self._since)
        else:
            self._since = None; self.quiet_seconds = 0.
        self._last_time = now
        p.update(released=released, settled=self.quiet_seconds >= 2.-1e-10)
        self.predicates = p
        return p

    @property
    def success(self):
        return bool(self.predicates and all(self.predicates.values()))
