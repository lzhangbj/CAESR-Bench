"""Joint targets with finite slew and atomic validation for D8.1 development.

No Cartesian/object servo, force injection or grasp constraint is exposed here.
"""
import numpy as np
import mujoco


class JointControl:
    def __init__(self, world):
        self.world = world
        m = world.m
        self.slew = np.array([.04 if m.jnt_type[m.actuator_trnid[i,0]] == mujoco.mjtJoint.mjJNT_SLIDE
                              else (1.0 if '_hand_' in m.actuator(i).name else .5) for i in range(m.nu)])
        self.groups = {side: {kind: np.array([i for i in range(m.nu)
            if m.actuator(i).name.startswith(f'{side}_{kind}_')], dtype=int)
            for kind in ('arm', 'hand')} for side in ('left', 'right')}

    def step(self, target):
        m, d = self.world.m, self.world.d
        target = np.asarray(target, dtype=float)
        if target.shape != (m.nu,) or not np.isfinite(target).all():
            raise ValueError('Expected one finite joint target per actuator')
        if np.any(target < m.actuator_ctrlrange[:, 0]) or np.any(target > m.actuator_ctrlrange[:, 1]):
            raise ValueError('Joint target outside declared actuator range')
        if np.any(d.xfrc_applied) or np.any(d.qfrc_applied):
            raise RuntimeError('External force injection is not legal robot control')
        delta = self.slew * m.opt.timestep
        d.ctrl[:] += np.clip(target - d.ctrl, -delta, delta)
        mujoco.mj_step(m, d)
        if np.any(d.warning.number) or not np.isfinite(d.qpos).all():
            raise RuntimeError('Invalid simulation: stop rather than accept automatic reset')

    def step_nominal(self, target):
        """One physics substep of the declared own-body feedforward servo."""
        m,d=self.world.m,self.world.d
        target=np.asarray(target,dtype=float)
        if target.shape!=(m.nu,) or not np.isfinite(target).all():
            raise ValueError('Expected one finite nominal position per actuator')
        if np.any(target<m.actuator_ctrlrange[:,0]) or np.any(target>m.actuator_ctrlrange[:,1]):
            raise ValueError('Nominal position outside declared actuator range')
        dofs=m.jnt_dofadr[m.actuator_trnid[:,0]]
        return self._step_nominal_validated(target,dofs)

    def _step_nominal_validated(self,target,dofs):
        """Substep after the immutable nominal target was validated once.

        The changing feedforward command, external-force guard, warning check
        and position-target slew still run at every original physics substep.
        """
        m,d=self.world.m,self.world.d
        command=np.clip(target+d.qfrc_bias[dofs]/m.actuator_gainprm[:,0],*m.actuator_ctrlrange.T)
        self.step(command)
        return command
