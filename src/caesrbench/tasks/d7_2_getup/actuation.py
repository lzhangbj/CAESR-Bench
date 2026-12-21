"""Explicit finite-effort position servos for the candidate get-up fixture.

No balance policy, reference motion, gravity compensation or root-force support.
"""
from dataclasses import dataclass
import mujoco as mj
import numpy as np


@dataclass(frozen=True)
class MotorParameters:
    kp: np.ndarray
    kd: np.ndarray
    effort: np.ndarray
    peak: np.ndarray
    velocity: np.ndarray
    slew: np.ndarray


class JointServo:
    def __init__(self, model, names, parameters):
        self.names=tuple(names)
        self.jids=np.array([model.joint(n).id for n in names])
        self.qadr=model.jnt_qposadr[self.jids].copy()
        self.vadr=model.jnt_dofadr[self.jids].copy()
        if not np.all(model.jnt_type[self.jids]==mj.mjtJoint.mjJNT_HINGE):
            raise ValueError('Only declared hinge joints are supported')
        self.limits=model.jnt_range[self.jids].copy()
        self.parameters=parameters
        for value in vars(parameters).values():
            if value.shape!=(len(names),) or not np.isfinite(value).all() or np.any(value<=0):
                raise ValueError('Finite positive motor parameters required')
        self.target=None
        self.last_torque=np.zeros(len(names))
        self.saturated=np.zeros(len(names),dtype=bool)

    def validate(self, target):
        target=np.array(target,dtype=float,copy=True)
        if target.shape!=(len(self.names),) or not np.isfinite(target).all():
            raise ValueError('Finite joint target vector required')
        if np.any(target<self.limits[:,0]) or np.any(target>self.limits[:,1]):
            raise ValueError('Target outside joint range')
        return target

    def initialize(self, target):
        """Fixture initialization only; not an agent endpoint."""
        self.target=self.validate(target)

    def apply(self, data, requested, dt):
        """Caller validates once before committing the action; one physics substep."""
        p=self.parameters
        self.target+=np.clip(requested-self.target,-p.slew*dt,p.slew*dt)
        q,qd=data.qpos[self.qadr],data.qvel[self.vadr]
        desired=p.kp*(self.target-q)-p.kd*qd
        # Declared DC motor torque-speed approximation from the reference spec.
        v=np.clip(qd,-p.velocity*(1+p.effort/p.peak),p.velocity*(1+p.effort/p.peak))
        lo=np.maximum(-p.effort,-p.peak*(1+v/p.velocity))
        hi=np.minimum(p.effort,p.peak*(1-v/p.velocity))
        tau=np.clip(desired,lo,hi)
        self.saturated=np.abs(tau-desired)>1e-9
        self.last_torque=tau.copy()
        data.qfrc_applied[:]=0.
        data.xfrc_applied[:]=0.
        data.qfrc_applied[self.vadr]=tau


class ActuationWorld:
    """Internal physics adapter. Data is maintainer-private, not an agent object."""
    def __init__(self, model, data, servo, control_dt=.02):
        self.model,self.data,self.servo=model,data,servo
        ratio=control_dt/model.opt.timestep
        if abs(round(ratio)-ratio)>1e-10 or ratio<1:
            raise ValueError('Control period must be an integral number of physics steps')
        self.substeps=round(ratio);self.control_dt=control_dt;self.ticks=0
        self.failed=False

    def step(self, targets, sample=None):
        if self.failed:raise RuntimeError('Numerically invalid fixture is closed')
        requested=self.servo.validate(targets)
        rows=[]
        for _ in range(self.substeps):
            self.servo.apply(self.data,requested,self.model.opt.timestep)
            mj.mj_step(self.model,self.data)
            if not np.isfinite(self.data.qpos).all() or not np.isfinite(self.data.qvel).all() or np.any(self.data.warning.number):
                self.failed=True
                raise RuntimeError('Numerical fault; not a scored physical failure')
            if sample is not None:
                mj.mj_forward(self.model,self.data)
                self._check_state()
                if hasattr(self.servo,'refresh'):self.servo.refresh(self.data)
                rows.append(sample())
        mj.mj_forward(self.model,self.data)
        self._check_state()
        if hasattr(self.servo,'refresh'):self.servo.refresh(self.data)
        self.ticks+=1
        return rows

    def _check_state(self):
        if (not np.isfinite(self.data.qpos).all() or not np.isfinite(self.data.qvel).all()
                or not np.isfinite(self.data.qacc).all() or np.any(self.data.warning.number)):
            self.failed = True
            raise RuntimeError('Numerical fault; not a scored physical failure')
